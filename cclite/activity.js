/* Activity tab shared by the native panel and the offline preview. */
(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const labels = {tool: '工具', model: '模型消息', user: '用户消息', system: '系统'};
  const number = value => value.toLocaleString('en-US');
  const shortTime = value => value ? value.slice(11, 19) : '—';
  const pageSize = 40;
  const retryLabels = {succeeded:'后续曾成功', retried:'已重试，未见成功', unseen:'未见可确认重试'};
  let report;
  let fetchPage;
  let filter = 'all';
  let cursors = [null];
  let result;
  let request = 0;
  let debounce;
  let clockEnabled = false;
  let silenceTimer = null;
  let locateFailure = false;
  let lineAnchor = null;
  let seed = null;
  let watermark = null;
  let unread = 0;
  let scope = null, returnScope = null;
  let directoryRequest = 0, groupOffset = 0;
  let openedLine = null, onlyNew = false;
  let retryOrigin = null, retryOffset = 0, retryEpoch = 0, evidenceEpoch = 0, retryPage = null, evidenceRun = null;

  function historyRows() {
    const log = report.activity || {};
    return [...(log.entries || []), ...(log.older_failures || []), ...(log.older_slow_tools || []), ...(log.older_history || [])];
  }

  function offlineRetries(origin, offset) {
    const records = report.activity?.retry_groups?.[origin.retry_group] || [];
    const failed = records.find(run => run.line === origin.line && run.status === 'failed');
    if (!failed) throw Error('这条失败记录已变化，请返回重新定位。');
    const later = records.filter(run => run.result_line > failed.result_line);
    const matches = later.filter(run => run.start_ms != null && failed.end_ms != null ?
      run.start_ms >= failed.end_ms : (run.start_line || 0) > failed.result_line);
    const successes = matches.filter(run => run.status === 'completed');
    const size = 20;
    return {origin:failed, count:matches.length, successes:successes.length, excluded:later.length - matches.length,
      latest:matches[0], first_success:successes[successes.length - 1], entries:matches.slice(offset, offset + size), page_size:size};
  }

  function retryLabel(run) {
    return {completed:'成功', failed:'失败', interrupted:'中止'}[run.status] || '结果未注明';
  }

  async function showRetryEvidence(run, focus = true) {
    const id = ++evidenceEpoch;
    evidenceRun = run;
    const title = $('retryEvidenceTitle'), body = $('retryEvidenceBody');
    $('retryEvidence').hidden = false;
    title.textContent = '原记录 #' + run.line;
    if (focus) { title.focus({preventScroll:true}); title.scrollIntoView({block:'nearest'}); }
    body.textContent = '正在读取原记录…';
    try {
      const row = fetchPage ? (await fetchPage({kind:'all', query:'#' + run.line, anchor:run.anchor},
        report.source_snapshot.generation)).entries[0] : historyRows().find(row => row.line === run.line && row.anchor === run.anchor);
      if (id !== evidenceEpoch) return;
      if (!row || row.anchor !== run.anchor) throw Error('该日志记录已变化，请重新选择。');
      const clock = row.updated_at || row.timestamp;
      const lines = [retryLabel(run) + (run.exit_code != null ? ' · 退出码 ' + run.exit_code : '') +
        (clock ? ' · ' + clock : ''), row.command, row.preview];
      if (row.result_excerpt && row.result_excerpt !== row.preview) lines.push(row.result_excerpt);
      body.textContent = lines.filter(Boolean).join('\n');
    } catch (error) { if (id === evidenceEpoch) body.textContent = error.message; }
  }

  async function loadRetries() {
    if (!retryOrigin || $('activityView').hidden) return;
    const id = ++retryEpoch;
    try {
      const page = fetchPage ? await fetchPage({retry_group:retryOrigin.retry_group, retry_line:retryOrigin.line, offset:retryOffset},
        report.source_snapshot.generation) : offlineRetries(retryOrigin, retryOffset);
      if (id !== retryEpoch) return;
      if (retryOffset && !page.entries.length) { retryOffset = 0; return loadRetries(); }
      if (retryPage && JSON.stringify(retryPage) === JSON.stringify(page)) return;
      retryPage = page;
      const host = $('retryRows');
      const pager = [$('retryPrev'), $('retryNext')].find(button => button === document.activeElement);
      const focused = host.contains(document.activeElement) ? document.activeElement.dataset.retryLine : '';
      host.replaceChildren();
      let caption = page.count ? '后续 ' + number(page.count) + ' 次 · 成功 ' + number(page.successes) +
        ' 次 · 最近结果 ' + retryLabel(page.latest) + ' #' + page.latest.line : '尚无可确认的同命令重试结果';
      if (page.excluded) caption += ' · ' + number(page.excluded) + ' 条并行或先后未明的记录已排除';
      $('retryStatus').textContent = caption;
      const first = $('firstRetrySuccess');
      first.hidden = !page.first_success;
      if (page.first_success) {
        first.textContent = '首次成功 #' + page.first_success.line;
        first.onclick = () => showRetryEvidence(page.first_success);
      }
      for (const run of page.entries) {
        const li = element('li'), button = element('button', 'history-link');
        button.type = 'button'; button.dataset.retryLine = run.line;
        button.textContent = '#' + run.line + ' · ' + retryLabel(run) + (run.exit_code != null ? ' · 退出码 ' + run.exit_code : '') +
          (run.turn_number ? ' · 第 ' + run.turn_number + ' 轮' : '') + (run.result_line !== run.line ? ' · 结果 #' + run.result_line : '');
        button.onclick = () => showRetryEvidence(run);
        li.append(button); host.append(li);
        if (focused === String(run.line)) button.focus({preventScroll:true});
      }
      $('retryPrev').hidden = !retryOffset;
      $('retryNext').hidden = retryOffset + page.entries.length >= page.count;
      if (pager?.hidden) host.querySelector('button')?.focus({preventScroll:true});
      if (evidenceRun) {
        const current = [...page.entries, page.first_success].find(run => run?.line === evidenceRun.line);
        if (current && current.anchor !== evidenceRun.anchor) showRetryEvidence(current, false);
        else if (!current) { ++evidenceEpoch; evidenceRun = null; $('retryEvidence').hidden = true; }
      }
    } catch (error) {
      if (id !== retryEpoch) return;
      clearRetryPage();
      $('retryStatus').textContent = error.message;
    }
  }

  function clearRetryPage() {
    ++evidenceEpoch;
    retryPage = evidenceRun = null;
    $('retryRows').replaceChildren();
    for (const id of ['retryEvidence','retryPrev','retryNext','firstRetrySuccess']) $(id).hidden = true;
  }

  function openRetries(row) {
    retryOrigin = row; retryOffset = 0;
    clearRetryPage();
    $('retryPanel').hidden = false;
    $('retryCommand').textContent = row.command;
    $('retryCwd').textContent = row.retry_cwd;
    $('retryTitle').textContent = '失败 #' + row.line + ' 的重试记录';
    $('retryStatus').textContent = '正在读取后续执行…';
    $('retryTitle').focus({preventScroll:true});
    $('retryPanel').scrollIntoView({block:'nearest'});
    loadRetries();
  }

  function closeRetries(restore) {
    const origin = retryOrigin;
    retryOrigin = null; ++retryEpoch; clearRetryPage();
    $('retryPanel').hidden = true;
    if (restore && origin) {
      const target = $('activityRows').querySelector('[data-retry-origin="' + origin.line + '"]') || $('activityStatus');
      target.focus({preventScroll:true}); target.scrollIntoView({block:'nearest'});
    }
  }
  $('closeRetries').onclick = () => closeRetries(true);
  $('retryPrev').onclick = () => { retryOffset = Math.max(0, retryOffset - retryPage.page_size); loadRetries(); };
  $('retryNext').onclick = () => { retryOffset += retryPage.page_size; loadRetries(); };

  function namesOf(row, group) {
    return group === 'program' ? row.programs || [] : Object.keys(row.files || {});
  }

  function setScope(value) {
    scope = value;
    $('subjectBar').hidden = !value;
    $('subjectLabel').textContent = value ? (value.group === 'file' ? '文件 · ' : '程序 · ') + value.subject +
      (value.start ? ' · ' + value.start + '–' + value.end : '') : '';
  }

  async function loadGroups() {
    const id = ++directoryRequest;
    if (!$('toolHistory').open || $('activityView').hidden || !report) return;
    const group = $('historyGroup').value, query = $('historySearch').value.trim();
    const host = $('historyGroups');
    try {
      let page;
      if (fetchPage) {
        page = await fetchPage({group, query, offset:groupOffset}, report.source_snapshot.generation);
      } else {
        const counts = new Map();
        for (const row of historyRows()) for (const name of namesOf(row, group)) {
          if (!name.toLowerCase().includes(query.toLowerCase())) continue;
          const item = counts.get(name) || {name, count:0, failures:0};
          item.count++;
          if (row.status === 'failed') item.failures++;
          counts.set(name, item);
        }
        const all = Array.from(counts.values()).sort((a,b) => b.count-a.count || a.name.localeCompare(b.name));
        page = {count:all.length, entries:all.slice(groupOffset, groupOffset + pageSize)};
      }
      if (id !== directoryRequest) return;
      if (!page.entries.length && groupOffset) { groupOffset = 0; return loadGroups(); }
      const focused = host.contains(document.activeElement) ? document.activeElement.dataset.name : null;
      host.replaceChildren();
      for (const item of page.entries) {
        const button = element('button', 'history-group');
        button.type = 'button'; button.dataset.name = item.name; button.title = item.name;
        button.append(element('span', '', item.name), element('small', 'meta', number(item.count) + ' 次' +
          (item.failures ? ' · ' + number(item.failures) + ' 次失败' : '')));
        button.onclick = () => openSubject(group, item.name);
        host.append(button);
        if (focused === item.name) button.focus({preventScroll:true});
      }
      $('historyCount').textContent = page.count ? (groupOffset + 1) + '–' + (groupOffset + page.entries.length) + ' / ' + page.count :
        '没有匹配的' + (group === 'program' ? '程序记录' : '文件路径');
      $('groupPrev').hidden = !groupOffset;
      $('groupNext').hidden = groupOffset + page.entries.length >= page.count;
    } catch (error) {
      if (id === directoryRequest) {
        host.replaceChildren(); $('historyCount').textContent = error.message;
        $('groupPrev').hidden = $('groupNext').hidden = true;
      }
    }
  }

  function openSubject(group, subject, range = {}) {
    setScope({group, subject, ...range});
    returnScope = null;
    $('returnHistory').hidden = true;
    $('toolHistory').open = false;
    $('historyGroup').value = group;
    $('activitySearch').value = '';
    selectFilter('tool', true);
    window.ContextReport.selectTab($('activityTab'));
  }

  $('historyGroup').onchange = $('historySearch').oninput = () => { groupOffset = 0; loadGroups(); };
  $('toolHistory').ontoggle = loadGroups;
  $('groupPrev').onclick = () => { groupOffset = Math.max(0, groupOffset - pageSize); loadGroups(); };
  $('groupNext').onclick = () => { groupOffset += pageSize; loadGroups(); };
  $('browseToolHistory').onclick = () => {
    window.ContextReport.selectTab($('activityTab'));
    $('toolHistory').open = true;
    $('toolHistory').querySelector('summary').focus();
  };
  $('clearSubject').onclick = () => { setScope(null); selectFilter('all'); $('toolHistory').open = true; $('historyGroup').focus(); };

  function showUnread(count) {
    if (unread === count) return;
    const anchor = count && window.scrollY > 0 && [...$('activityRows').children].find(row => row.getBoundingClientRect().bottom > 0);
    const top = anchor && anchor.getBoundingClientRect().top;
    unread = count;
    const button = $('activityUnread');
    button.hidden = !count;
    if (count) button.textContent = '有 ' + number(count) + ' 条新活动 · 回到最新';
    if (anchor) window.scrollBy({top:anchor.getBoundingClientRect().top - top, behavior:'instant'});
  }

  function readingHistory() {
    const rows = $('activityRows');
    return unread > 0 || cursors.length > 1 || !!lineAnchor || rows.contains(document.activeElement) ||
      !!rows.querySelector('details[open]') || rows.getBoundingClientRect().top < -8;
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function compactTokens(value) {
    if (value == null) return '—';
    if (value >= 1e6) return (value / 1e6).toFixed(1) + 'M';
    if (value >= 1e3) return (value / 1e3).toFixed(1) + 'k';
    return number(value);
  }

  function formatDuration(ms) {
    if (ms == null) return null;
    if (ms < 1000) return Math.round(ms) + 'ms';
    const sec = ms / 1000;
    if (sec < 60) return sec.toFixed(1).replace(/\.0$/, '') + 's';
    return Math.floor(sec / 60) + 'm ' + Math.floor(sec % 60) + 's';
  }

  function renderActivityTime() {
    const activity = report.activity || {};
    updateWaitTimes();
    const label = $('activityTimeLabel');
    const value = $('activityTime');
    const running = Boolean(fetchPage && activity.running);
    value.parentElement.classList.toggle('is-running', running);
    if (running) {
      const recordedAt = activity.last_activity_at;
      const since = Date.parse(recordedAt);
      label.textContent = '静默时长';
      if (Number.isFinite(since)) {
        const total = Math.max(0, Math.floor((Date.now() - since) / 1000));
        const hours = Math.floor(total / 3600);
        const minutes = Math.floor(total / 60) % 60;
        const seconds = total % 60;
        value.textContent = (hours ? hours + 'h ' : '') +
          (hours || minutes ? minutes + 'm ' : '') + seconds + 's';
        value.title = '距最近活动 · ' + recordedAt;
      } else {
        value.textContent = '—';
        value.title = '最近活动没有时间记录';
      }
      return;
    }
    const ended = activity.ended_at;
    const time = ended || activity.latest_at;
    label.textContent = ended ? (activity.end_kind === 'aborted' ? '中止于' : '结束于') : '最近活动';
    value.textContent = shortTime(time);
    value.title = time || '';
  }

  function updateWaitTimes() {
    const live = fetchPage && clockEnabled && report.activity?.running;
    const until = live ? Date.now() : Date.parse(report.summary.end || report.activity?.last_activity_at);
    for (const time of $('pendingCalls').querySelectorAll('time')) {
      const start = Date.parse(time.dateTime);
      time.textContent = Number.isFinite(start) && until >= start ? formatDuration(Math.floor((until - start) / 1000) * 1000) : '—';
    }
  }

  function renderWaiting() {
    const activity = report.activity || {};
    const calls = activity.pending_tools || [];
    $('pendingTools').hidden = !activity.running && !calls.length;
    const live = fetchPage && activity.running;
    $('pendingTitle').textContent = live ? '正在等什么' : fetchPage ? '日志中的待返回工具' : '快照中的待返回工具';
    $('pendingScope').textContent = calls.length ? calls.length + ' 个待返回' : '';
    const list = $('pendingCalls');
    list.replaceChildren();
    for (const call of calls) {
      const row = element('li');
      const subject = element('span', 'pending-subject');
      subject.append(element('strong', '', call.label));
      if (call.command) subject.append(element('code', 'pending-command', call.command));
      const turn = report.turns.findIndex(t => t.turn_id === call.turn_id);
      const position = element('span', 'meta', ['L' + call.line, turn >= 0 ? '轮次 ' + (turn + 1) : '轮次未知'].join(' · '));
      const time = element('time');
      time.dateTime = call.timestamp || '';
      time.title = call.timestamp ? '开始于 ' + call.timestamp : '开始时间未记录';
      row.append(subject, position, time);
      list.append(row);
    }
    if (!calls.length && activity.running) list.append(element('li', 'meta', '日志中暂无可识别的待返回工具'));
  }

  function syncClock() {
    const ticking = clockEnabled && report?.activity?.running && !document.hidden;
    if (ticking && silenceTimer === null) {
      renderActivityTime();
      silenceTimer = setInterval(renderActivityTime, 1000);
    } else if (!ticking) {
      clearInterval(silenceTimer);
      silenceTimer = null;
    }
  }

  function renderStrip() {
    const summary = report.summary;
    const activity = report.activity || {};
    $('activityLatest').textContent = activity.latest_line == null ? '—' : '#' + activity.latest_line;
    renderWaiting();
    renderActivityTime();
    syncClock();
    const current = summary.current_input;
    const windowSize = summary.current_window;
    const ratio = current != null && windowSize ? (100 * current / windowSize).toFixed(1) + '%' : null;
    $('activityWindow').textContent = [ratio, compactTokens(current)].filter(Boolean).join(' · ');
    $('activityWindow').title = (current == null ? '—' : number(current)) + ' / ' + (windowSize ? number(windowSize) : '—') + ' tokens';
    const speed = summary.output_speed?.latest;
    $('activityOutputSpeed').textContent = formatOutputSpeed(speed);
    $('outputSpeedSource').textContent = speed ? '上次计量 ' + shortTime(speed.completed_at) :
      (fetchPage && activity.running ? '等待回复计量' : '暂无回复计量');
    $('outputSpeedCard').title = speed ? '最近可测速的已完成回复 · L' + speed.line + ' · ' + speed.completed_at +
      ' · ' + number(speed.content_tokens) + ' 正文 Token / ' + (speed.duration_ms / 1000).toFixed(3) + ' 秒' :
      '需要同一条已完成模型消息的正文 Token 数和起止时间';
    const failures = activity.failures || 0;
    $('activityFailures').textContent = number(failures);
    const turns = activity.failure_turns || [];
    const label = activity.running && turns.length > 1 ? '运行中 ' + turns.length + ' 轮失败' :
      activity.ended_at && !activity.running ? '最近一轮失败' : '本轮失败';
    $('failureScopeLabel').textContent = label;
    $('activityTurnFailures').textContent = activity.turn_failures == null ? '—' : number(activity.turn_failures);
    $('activityTurnFailuresCard').disabled = activity.turn_failures == null;
    $('activityTurnFailuresCard').title = turns.length ? '查看' + label + '，最近发生的排在最前' : '缺少可识别的轮次';
    if (!fetchPage) $('failureSummary').classList.toggle('has-failures', activity.turn_failures > 0);
  }

  function offlinePage(query, before) {
    const activity = report.activity || {};
    const failed = filter === 'failure' || filter === 'turn_failure';
    const order = row => failed ? row.updated_line ?? row.line : row.line;
    const entries = activity.entries || [];
    const loaded = lineAnchor || scope || failed ? historyRows() : entries;
    const lower = query.toLowerCase();
    const byNumber = /^#\d+$/.test(lower);
    const matches = loaded.filter(row => {
      if (scope && !namesOf(row, scope.group).includes(scope.subject)) return false;
      if (scope?.command_records && !row.command_record) return false;
      if (scope?.start && (!row.timestamp || row.timestamp.slice(0,10) < scope.start || row.timestamp.slice(0,10) > scope.end)) return false;
      if (failed ? row.status !== 'failed' : filter !== 'all' && row.kind !== filter) return false;
      if (failed && $('retryFilter').value && row.retry_state !== $('retryFilter').value) return false;
      if (filter === 'turn_failure' && !activity.failure_turns?.includes(row.turn_id)) return false;
      if (byNumber) return '#' + row.line === lower && (!lineAnchor || row.anchor === lineAnchor);
      return !lower || [row.label, row.preview, row.command, row.exit_code].join(' ').toLowerCase().includes(lower);
    });
    if (failed || scope) matches.sort((a, b) => order(b) - order(a));
    const older = before == null ? matches : matches.filter(row => order(row) < before);
    return {entries: older.slice(0, pageSize), count: matches.length,
            next_before_line: older.length > pageSize ? order(older[pageSize - 1]) : null};
  }

  function renderCard(row) {
    const red = row.status === 'failed';
    const card = element('li', 'activity-card');
    card.dataset.kind = red ? 'failure' : row.kind;
    card.dataset.line = row.line;
    card.tabIndex = -1;

    const head = element('div', 'activity-row-head');
    const line = element('span', 'activity-line', '#' + row.line);
    line.title = 'JSONL 行号';
    const badge = element('span', 'activity-badge', red ? '工具失败' : labels[row.kind] || '活动');
    head.append(line, badge);
    if (scope || lineAnchor || onlyNew) {
      const turn = row.turn_number ? '第 ' + row.turn_number + ' 轮' : row.turn_id ? '轮次 ' + row.turn_id : '轮次未知';
      head.append(element('span', 'activity-detail', turn));
      if (row.updated_line && row.updated_line !== row.line) head.append(element('span', 'activity-detail', '结果 #' + row.updated_line));
    }
    if (row.status === 'interrupted') head.append(element('span', 'activity-detail', '已中止'));
    if (row.exit_code != null && (red || lineAnchor || scope)) head.append(element('span', 'activity-detail', '退出码 ' + row.exit_code));
    if ((lineAnchor || scope) && row.kind === 'tool' && row.exit_code == null && row.status) {
      const state = {failed:'失败', completed:'已完成', success:'成功', interrupted:'已中止'}[row.status];
      if (state && row.status !== 'interrupted') head.append(element('span', 'activity-detail', state));
    }
    if (scope && row.exit_code == null && !row.status) head.append(element('span', 'activity-detail', '结果未记录'));
    const elapsed = formatDuration(row.duration_ms);
    if (elapsed) {
      const duration = element('span', 'activity-detail', elapsed);
      duration.title = '日志记录耗时';
      head.append(duration);
    }
    if (row.output_speed) {
      const rate = element('span', 'activity-detail', formatOutputSpeed(row.output_speed));
      rate.title = number(row.output_speed.content_tokens) + ' 正文 Token / ' + (row.output_speed.duration_ms / 1000).toFixed(3) + ' 秒';
      head.append(rate);
    }
    const observed = red && row.updated_at ? row.updated_at : row.timestamp;
    const time = element('time', 'activity-clock', shortTime(observed));
    if (observed) {
      time.dateTime = observed;
      time.title = observed;
    }
    head.append(time);
    card.append(head);

    if (row.kind === 'tool' || row.kind === 'system') {
      card.append(element('div', 'activity-label', row.label));
    }
    if (row.preview) {
      const text = element('p', 'activity-preview', red ? row.preview.split(/\r?\n/).find(line => line.trim()) : row.preview);
      text.title = row.preview;
      card.append(text);
    } else if (row.kind === 'user' || row.kind === 'model') {
      card.append(element('p', 'small', '此条消息没有可见文本'));
    }
    if (row.command) {
      const command = element('code', 'activity-command', row.command);
      command.title = row.command;
      card.append(command);
    }
    if ((scope || lineAnchor) && row.result_excerpt && row.result_excerpt !== row.preview) {
      const details = element('details', 'inline-details');
      details.append(element('summary', '', '工具结果预览'), element('pre', 'replay-detail', row.result_excerpt));
      card.append(details);
    }
    if ((row.preview || '').length > 180 || (row.command || '').length > 100 || (red && row.preview?.includes('\n'))) {
      const details = element('details', 'inline-details');
      details.append(element('summary', '', '展开记录预览'));
      if (row.command) details.append(element('pre', 'replay-detail', row.command));
      if (row.preview) details.append(element('pre', 'replay-detail', row.preview));
      card.append(details);
    }
    if (row.programs?.length) {
      const programs = element('div', 'history-links');
      for (const program of row.programs) {
        const link = element('button', 'history-link', program);
        link.title = '查看此程序的执行历史'; link.type = 'button';
        link.onclick = () => openSubject('program', program);
        programs.append(link);
      }
      card.append(programs);
    }
    if (row.paths?.length || row.files) {
      const detail = element('details', 'inline-details');
      const paths = row.files ? Object.keys(row.files) : row.paths;
      detail.append(element('summary', '', '文件路径 · ' + paths.length));
      detail.open = scope?.group === 'file';
      for (const path of paths) {
        const actions = row.files?.[path];
        if (!actions) { detail.append(element('code', 'activity-command', path)); continue; }
        const link = element('button', 'history-link path-link', actions.join(' / ') + ' · ' + path);
        link.title = '查看此文件的活动历史'; link.type = 'button';
        link.onclick = () => openSubject('file', path);
        detail.append(link);
        if (row.patches?.[path]) {
          const diff = element('details', 'inline-details');
          const pre = element('pre', 'replay-detail diff-view');
          for (const rawLine of String(row.patches[path]).split(/\r?\n/)) {
            const cls = rawLine.startsWith('@@') ? 'diff-line diff-hunk' :
              (rawLine.startsWith('+') && !rawLine.startsWith('+++')) ? 'diff-line diff-add' :
              (rawLine.startsWith('-') && !rawLine.startsWith('---')) ? 'diff-line diff-del' : 'diff-line';
            pre.append(element('span', cls, rawLine));
          }
          diff.append(element('summary', '', '日志补丁预览'), pre);
          detail.append(diff);
        }
      }
      card.append(detail);
    }
    if (scope && row.anchor) {
      const link = element('button', 'history-link', '定位日志 #' + row.line);
      link.onclick = () => {
        const saved = {scope, cursors:[...cursors], query:$('activitySearch').value, filter, line:row.line};
        window.ContextActivity.openLine(row);
        returnScope = saved; $('returnHistory').hidden = false;
      };
      card.append(link);
    }
    if (red && row.retry_group) {
      const retries = element('button', 'history-link', (retryLabels[row.retry_state] || '同命令重试') + ' · 查看记录');
      retries.type = 'button'; retries.dataset.retryOrigin = row.line;
      retries.onclick = () => openRetries(row); card.append(retries);
    } else if (red && row.command_record) {
      card.append(element('small', 'meta', '缺少可核对的命令或工作目录'));
    }
    return card;
  }

  function changeStatus(text) {
    if ($('activityStatus').textContent !== text) $('activityStatus').textContent = text;
  }

  function renderPage() {
    const host = $('activityRows');
    const focusedLine = host.contains(document.activeElement) ? document.activeElement.dataset.line : null;
    host.replaceChildren();
    const entries = result?.entries || [];
    for (const row of entries) host.append(renderCard(row));
    if (!entries.length) host.append(element('li', 'activity-empty', lineAnchor ? '这条记录已变化或未包含在快照中。' : '没有符合条件的活动'));
    const older = cursors.length > 1;
    $('activityNewest').hidden = !older;
    $('activityPrev').disabled = !older;
    $('activityNext').disabled = result?.next_before_line == null;
    const loaded = report.activity?.entries?.length || 0;
    const total = report.activity?.total || 0;
    const label = onlyNew ? '本次打开后新增失败' : filter === 'turn_failure' ? $('failureScopeLabel').textContent : filter === 'failure' ? '累计失败' : '';
    let caption = (label ? label + ' · ' : '') + number(result?.count || 0) + ' 项 · # 为日志行号';
    if (!fetchPage && lineAnchor && entries.length) caption += ' · 离线工具记录';
    else if (!fetchPage) caption += !scope && loaded < total ? ' · 离线预览最近 ' + number(loaded) + ' 项' +
      (label && report.activity.older_failures?.length ? '及最近失败记录' : '') : ' · 离线快照';
    changeStatus(caption);
    if (locateFailure) {
      locateFailure = false;
      const target = host.querySelector('.activity-card') || $('activityStatus');
      target.focus({preventScroll: true});
      target.scrollIntoView({block: 'nearest'});
    } else if (focusedLine) {
      Array.from(host.children).find(card => card.dataset.line === focusedLine)?.focus({preventScroll: true});
    }
  }

  async function load({background = false} = {}) {
    if ($('activityView').hidden || !report) return;
    if (fetchPage && !report.source_snapshot.generation) return;
    clearTimeout(debounce);
    const id = ++request;
    const query = $('activitySearch').value.trim();
    const before = cursors[cursors.length - 1];
    if (!background) {
      $('activityRows').replaceChildren();
      $('activityPrev').disabled = true;
      $('activityNext').disabled = true;
      changeStatus('正在读取活动…');
    }
    try {
      let page;
      if (seed && filter === 'all' && !query && before == null && !lineAnchor && !scope) {
        const entries = seed.entries;
        if (!background || watermark == null || !readingHistory() || seed.next_before_line == null ||
            entries[entries.length - 1]?.line <= watermark) {
          page = {...seed, newer_count:entries.filter(row => row.line > watermark).length};
        }
      }
      if (!page) page = fetchPage
        ? await fetchPage({kind: filter, query, before_line: before, anchor:lineAnchor, after_line:watermark,
          ...scope, failed_after:onlyNew ? openedLine : null, retry_state:$('retryFilterLabel').hidden ? null : $('retryFilter').value || null},
          report.source_snapshot.generation)
        : offlinePage(query, before);
      if (id !== request) return;
      if (background && result && readingHistory()) {
        if (seed && page.entries === seed.entries && seed.next_before_line > watermark) {
          page = await fetchPage({kind:filter, query, before_line:before, after_line:watermark, anchor:lineAnchor}, report.source_snapshot.generation);
          if (id !== request) return;
        }
        showUnread(page.newer_count ?? 0);
        return;
      }
      if (before == null || watermark == null) watermark = page.head_line ?? page.entries[0]?.line ?? 0;
      result = page;
      renderPage();
    } catch (error) {
      if (id === request) {
        if (!background) $('activityRows').replaceChildren();
        changeStatus(error.message);
      }
    }
  }

  function resetPage(pages = [null]) {
    cursors = pages;
    watermark = null;
    showUnread(0);
    return load();
  }

  function showNewest() { return resetPage(); }

  function selectFilter(kind, locate = false, anchor = null, pages) {
    onlyNew = kind === 'new_failure';
    if (onlyNew) kind = 'failure';
    filter = kind;
    $('retryFilterLabel').hidden = kind !== 'failure' && kind !== 'turn_failure';
    if (retryOrigin) closeRetries(false);
    lineAnchor = anchor;
    locateFailure = locate;
    for (const button of $('activityFilters').querySelectorAll('[data-filter]')) {
      button.setAttribute('aria-pressed', String(button.dataset.filter === (kind === 'turn_failure' ? 'failure' : kind)));
    }
    return resetPage(pages);
  }

  $('activityFilters').onclick = event => {
    const button = event.target.closest('[data-filter]');
    if (button) {
      if (['model', 'user', 'system'].includes(button.dataset.filter)) setScope(null);
      selectFilter(button.dataset.filter);
    }
  };
  function openFailures(kind) {
    setScope(null); returnScope = null; $('returnHistory').hidden = true;
    $('activitySearch').value = '';
    $('retryFilter').value = '';
    selectFilter(kind, true);
    window.ContextReport.selectTab($('activityTab'));
  }
  $('activityFailuresCard').onclick = () => openFailures('failure');
  $('activityTurnFailuresCard').onclick = () => openFailures('turn_failure');
  $('newFailures').onclick = () => openFailures('new_failure');
  $('retryFilter').onchange = () => { if (retryOrigin) closeRetries(false); showNewest(); };
  $('returnHistory').onclick = () => {
    if (!returnScope) return;
    const saved = returnScope;
    returnScope = null; $('returnHistory').hidden = true;
    setScope(saved.scope); $('activitySearch').value = saved.query;
    selectFilter(saved.filter, false, null, saved.cursors).then(() =>
      $('activityRows').querySelector('[data-line="' + saved.line + '"]')?.focus());
  };
  $('activitySearch').oninput = () => {
    lineAnchor = null;
    request++;
    clearTimeout(debounce);
    debounce = setTimeout(showNewest, 150);
  };
  $('activityNewest').onclick = showNewest;
  $('activityUnread').onclick = () => {
    showNewest();
    $('activityStatus').focus({preventScroll:true});
    $('activityView').scrollIntoView({block:'start'});
  };
  $('activityPrev').onclick = () => {
    if (cursors.length > 1) cursors.pop();
    load();
  };
  $('activityNext').onclick = () => {
    if (result?.next_before_line != null) {
      cursors.push(result.next_before_line);
      load();
    }
  };

  window.ContextActivity = {
    openSubject,
    navigationState() {
      return {filter:onlyNew ? 'new_failure' : filter, query:$('activitySearch').value,
        retry:$('retryFilter').value, cursors:[...cursors], scope, returnScope, lineAnchor, retryOrigin};
    },
    restoreNavigation(state) {
      setScope(state.scope); returnScope = state.returnScope; $('returnHistory').hidden = !returnScope;
      $('activitySearch').value = state.query; $('retryFilter').value = state.retry;
      selectFilter(state.filter, false, state.lineAnchor, state.cursors);
      if (state.retryOrigin) openRetries(state.retryOrigin);
    },
    observe(line, count, crossing) {
      openedLine = line;
      const button = $('newFailures');
      button.hidden = false; button.disabled = !count;
      const label = '本次打开后新增 ' + number(count);
      if (button.textContent !== label) button.textContent = label;
      $('failureSummary').classList.toggle('has-failures', count > 0);
      const flag = $('windowCrossing');
      flag.hidden = !crossing;
      const text = crossing ? '越过 80% · R' + crossing.step : '';
      if (flag.textContent !== text) flag.textContent = text;
    },
    seedPage(page) { seed = page || null; },
    patchPage(delta) {
      if (!seed || !delta) return;
      const rows = new Map([...seed.entries, ...delta.changed].map(row => [row.line, row]));
      const entries = delta.lines.map(line => rows.get(line));
      seed = entries.every(Boolean) ? {entries, count:delta.count, next_before_line:delta.next_before_line, head_line:delta.head_line} : null;
    },
    openLine(hit, fromSlowTurn = false) {
      setScope(null); returnScope = null; $('returnHistory').hidden = true;
      if (!fromSlowTurn) window.ContextReport.clearSlowOrigin();
      window.ContextReport.selectTab($('activityTab'));
      $('activitySearch').value = '#' + hit.line;
      selectFilter('all', true, hit.anchor);
    },
    openSubject(group, subject) {
      window.ContextReport.selectTab($('activityTab'));
      openSubject(group, subject);
    },
    visibilityChanged() {
      if (!$('activityView').hidden) {
        load(); loadGroups(); loadRetries();
      } else {
        clearTimeout(debounce);
        request++;
        locateFailure = false;
      }
    },
    useLive(loader) {
      fetchPage = loader;
      window.ContextReport.selectTab($('activityTab'));
    },
    setClock(enabled) {
      clockEnabled = enabled;
      syncClock();
    },
    update(next, sourceChanged) {
      const revision = report?.activity?.revision;
      const scopeChanged = filter === 'turn_failure' && JSON.stringify(next.activity?.failure_turns) !==
        JSON.stringify(report?.activity?.failure_turns);
      report = next;
      renderStrip();
      if (sourceChanged) {
        closeRetries(false);
        $('retryFilter').value = '';
        setScope(null); returnScope = null; $('returnHistory').hidden = true;
        onlyNew = false; groupOffset = 0; directoryRequest++;
        $('toolHistory').open = false; $('historySearch').value = '';
      } else if (revision !== report.activity?.revision) {
        if ($('toolHistory').open) loadGroups();
        if (retryOrigin) loadRetries();
      }
      if (sourceChanged || scopeChanged) {
        if (sourceChanged && lineAnchor) { lineAnchor = null; $('activitySearch').value = ''; }
        cursors = [null];
        result = null;
        watermark = null;
        showUnread(0);
        request++;
      }
      if (!$('activityView').hidden && (sourceChanged || scopeChanged || revision !== report.activity?.revision)) {
        load({background: !!result});
      }
    },
  };
})();
