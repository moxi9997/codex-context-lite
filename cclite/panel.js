/* MCP Apps bridge; bundled inline by resources/read. No fetch or external assets. */
(() => {
  'use strict';
  const api = window.ContextReport;
  const activity = window.ContextActivity;
  const insights = window.ContextInsights;
  const allSessions = '__insights__';
  const sidebar = document.documentElement.dataset.entrypoint === 'global';
  const byId = id => document.getElementById(id);
  document.body.dataset.panelState = 'waiting';
  const box = byId('liveSlot');
  box.hidden = false;
  box.className = 'live-controls';
  box.innerHTML = `<div class="live-selector"><i class="live-dot" aria-hidden="true"></i>
    <select id="liveSessionSelect" aria-label="选择本地会话" disabled>
      ${sidebar ? '' : '<option value="">[本会话] 当前聊天</option>'}
      <option value="${allSessions}">所有会话 · Insights</option>
    </select></div>
    <div class="toolbar" aria-label="实时面板控制">
      <span id="liveStatus" role="status">正在连接 Codex…</span>
      <button id="liveAlertsBtn" type="button" class="alerts-btn" aria-haspopup="dialog" title="主动异常提醒设置">🔔</button>
      <button id="livePause" aria-pressed="false">暂停更新</button><button id="liveRefresh">刷新</button>
      <button id="panelVersion" type="button" class="panel-version" aria-haspopup="dialog" title="当前面板加载的版本 · 点击检查更新"></button>
    </div>
    <div id="liveAlertBanner" class="alert-banner" role="alert" hidden>
      <span id="liveAlertText"></span>
      <div class="toolbar"><button type="button" id="liveAlertLocate" hidden>定位</button><button type="button" id="liveAlertDismiss">知道了</button></div>
    </div>
    <p id="liveSessionsError" class="small" role="status" hidden></p>
    <p id="locateNotice" class="small" role="status" hidden>日志记录已变化，请返回会话汇总重新定位。</p>`;
  byId('panelVersion').textContent = 'v' + document.documentElement.dataset.version;
  byId('footer').hidden = true;
  const picker = byId('liveSessionSelect');
  const titleRow = byId('reportTitleRow');
  const backToInsights = byId('backToInsights');
  const range = byId('insightsRange');
  const dateReset = byId('insightsDayReset');
  const insightControls = byId('insightsControls');
  box.querySelector('.toolbar').prepend(insightControls);
  byId('theme').remove();
  byId('chooseSource').classList.add('hide');
  byId('sourceStatus').textContent = '点开条目可从本机日志读取全文。';

  let serial = 0, origin = null, connected = false, stopped = false;
  let timer = null, busy = false, paused = false, failures = 0;
  let chatInterval = 1500;
  let source = sidebar ? allSessions : null, revision = null, binding = null, epoch = 0;
  let meterDate = null;
  let overviewOrigin = null;
  let pendingTarget = null;
  const observations = new Map();
  const views = ['activity', 'history', 'browser'];
  let loaded = -1, wanted = 0;
  api.hasBinding = () => loaded >= 0 && binding !== null;
  function tabView(id) { return id === 'activityTab' ? 0 : id === 'browserTab' ? 2 : 1; }
  function syncLoading(message) {
    const tab = document.querySelector('.report-tabs [aria-selected="true"]');
    const loading = source !== allSessions && loaded >= 0 && tabView(tab.id) > loaded;
    const notice = byId('viewLoading');
    notice.hidden = !loading;
    if (loading) notice.textContent = message || (tab.id === 'browserTab' ? '正在读取上下文条目…' : '正在读取请求历史…');
    for (const panel of document.querySelectorAll('.report-tabs ~ [role="tabpanel"]')) {
      panel.classList.toggle('view-pending', loading && panel.id === tab.getAttribute('aria-controls'));
    }
  }
  document.addEventListener('context-view', event => {
    if (source === allSessions) return;
    wanted = Math.max(wanted, tabView(event.detail));
    syncLoading();
    if (wanted > loaded && !busy && connected) refresh();
  });
  let currentSource = null;
  let loadingSessions = false;
  let hostTheme = null;
  const preferredDark = window.matchMedia('(prefers-color-scheme: dark)');
  const pending = new Map();
  const fullTexts = new Map();
  function status(message, state = 'ready') {
    const label = byId('liveStatus');
    if (label.textContent !== message) label.textContent = message;
    document.body.dataset.panelState = state;
    activity.setClock(state === 'ready' && !paused && !stopped && source !== allSessions);
  }
  function updatePickerTooltip() {
    const selected = picker.selectedOptions[0];
    picker.title = selected?.title || selected?.text || '';
    if (binding?.matching_files > 1) picker.title += '\n' + binding.matching_files + ' 份本地日志';
  }
  function post(value) {
    window.parent.postMessage(value, origin && origin !== 'null' ? origin : '*');
  }
  function rpc(method, params) {
    return new Promise((resolve, reject) => {
      const id = 'context-lite-' + (++serial);
      const timeout = setTimeout(() => {pending.delete(id);reject(Error('宿主响应超时，请检查本地 MCP 是否已启用。'));}, 30000);
      pending.set(id, {resolve, reject, timeout});
      post({jsonrpc:'2.0', id, method, params});
    });
  }
  async function call(name, args = {}) {
    const result = await rpc('tools/call', {name, arguments:args});
    if (result.isError) throw Error((result.content || []).filter(x => x.type === 'text').map(x => x.text).join('\n') || '本地读取失败');
    const data = result._meta?.contextLite;
    if (!data) throw Error('宿主未传递面板数据；请检查 MCP Apps 支持。');
    return data;
  }
  function syncTheme() {
    const next = hostTheme || (preferredDark.matches ? 'dark' : 'light');
    if (document.documentElement.dataset.theme !== next) document.documentElement.dataset.theme = next;
  }
  function applyTheme(context) {
    if (context?.theme === 'light' || context?.theme === 'dark') {
      hostTheme = context.theme;
      syncTheme();
    }
  }
  preferredDark.addEventListener('change', syncTheme);
  syncTheme();
  function schedule() {
    clearTimeout(timer);
    const interval = source === allSessions ? 10000 : chatInterval;
    if (!stopped && !paused && !document.hidden && connected) timer = setTimeout(refresh, Math.min(30000, interval * 2 ** failures));
  }
  function apply(data) {
    if (data.kind === 'unbound') {
      window.ContextSnippet.close();
      revision = null;binding = null;
      fleetKey = null; api.renderFleet(null);
      chatInterval = 1500;
      if (!source) currentSource = null;
      updatePickerTooltip();
      status(data.message || '未绑定会话。', 'unbound');
      document.dispatchEvent(new CustomEvent('context-load-error', {detail:'当前面板未绑定会话。'}));
      return;
    }
    if (!['reset', 'patch', 'unchanged'].includes(data.kind)) return;
    if (data.kind === 'patch' && data.base_revision !== revision) {
      revision = null;
      throw Error('快照版本已变化，正在重新同步。');
    }
    document.body.dataset.panelState = 'ready';
    binding = data.binding;
    if (data.kind === 'reset') {
      fullTexts.clear();
      activity.seedPage(data.first_page);
      api.update(data.report);
    } else if (data.kind === 'patch') {
      activity.patchPage(data.feed_delta);
      api.applyPatch(data.patch);
    }
    revision = data.revision;
    const snapshot = api.get().source_snapshot;
    let observation = observations.get(snapshot.generation);
    if (!observation) {
      observation = {opened_line:api.get().summary.lines, failures:0, crossing:null};
      observations.set(snapshot.generation, observation);
    } else if (data.observation?.opened_line === observation.opened_line) {
      Object.assign(observation, data.observation);
    }
    activity.observe(observation.opened_line, observation.failures, observation.crossing);
    byId('windowCrossing').onclick = () => {
      if (!binding || !observation.crossing) return;
      if (loaded >= 2) { api.openInsightTarget('occupancy', observation.crossing); return; }
      pendingTarget = {sourceId:binding.source_id, action:'occupancy', anchor:observation.crossing};
      api.selectTab(byId('browserTab'));
    };
    const history = snapshot.incomplete_history ? ' · 前段日志不完整' :
      snapshot.parts > 1 ? ` · 已续接 ${snapshot.parts} 段日志` : '';
    const tail = (data.pending_bytes ? ' · 等待末行写完' : '') + history;
    const log = api.get().activity;
    chatInterval = log?.ended_at && !log.running && !data.pending_bytes ? 12000 : 1500;
    status((paused ? '更新已暂停' : chatInterval === 12000 ? '本轮已结束 · 12 秒检查' : '自动更新 · 1.5 秒检查') + tail);
    byId('liveStatus').title = '上次检查 ' + new Date().toLocaleTimeString();
    if (!source) currentSource = binding?.source_id || null;
    if (!source && binding?.title) {
      const current = picker.options[0];
      const label = '[本会话] ' + binding.title;
      if (current.text !== label) current.text = current.title = label;
    }
    updatePickerTooltip();
    evaluateAlerts(api.get(), observation);
    if (binding?.source_id && (fleetKey !== binding.source_id || data.kind !== 'unchanged')) {
      loadFleet(binding.source_id);
    }
    if (pendingTarget) {
      const {sourceId, action, anchor} = pendingTarget;
      if ((action === 'occupancy' || action === 'compaction') && ['history', 'activity'].includes(api.get().view)) return;
      pendingTarget = null;
      if (action.startsWith('activity-') && binding?.source_id === sourceId && anchor) {
        activity.openLine(anchor);
      } else if (action === 'program' && binding?.source_id === sourceId && anchor) {
        activity.openSubject('program', anchor.name, {...anchor.range, command_records:true});
      } else if (anchor) {
        byId('locateNotice').hidden = binding?.source_id === sourceId && api.openInsightTarget(action, anchor);
      } else {
        api.selectTab(byId('activityTab'));
      }
    }
  }
  async function refresh() {
    if (busy || !connected || stopped) return;
    if (!hostTheme) syncTheme();
    clearTimeout(timer);busy = true;
    const started = epoch;
    try {
      const args = {};
      if (source === allSessions) {
        const days = Number(range.value);
        if (meterDate) args.meter_date = meterDate;
        else if (days) args.meter_days = days;
        if (revision) args.since = revision;
        const data = await call('context_insights', args);
        if (started !== epoch) return;
        if (data.kind !== 'unchanged') {
          insights.render(data, openInsightChat, selectMeterDate, args => call('context_search', args), phase_source => {
            const scope = {phase_source};
            if (meterDate) scope.meter_date = meterDate;
            else if (days) scope.meter_days = days;
            return call('context_insights', scope);
          }, noteArgs => call('context_note_save', noteArgs));
          revision = data.revision;
        }
        byId('insightsView').removeAttribute('aria-busy');
        if (overviewOrigin) {
          const row = overviewOrigin.action === 'largest' ? byId('largestSource') :
            insights.sessionControl(overviewOrigin.id, overviewOrigin.action);
          if (!row && overviewOrigin.action.startsWith('activity-')) insights.restoreHitFocus(overviewOrigin.id, overviewOrigin.action);
          window.scrollTo(0, overviewOrigin.top);
          (row || byId('insightsSearch')).focus({preventScroll:true});
          row?.scrollIntoView({block:'nearest'});
          overviewOrigin = null;
        }
        failures = 0;
        const syncedAt = new Date().toLocaleTimeString('zh-CN', {hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false});
        status(paused ? '更新已暂停' : '已同步 ' + syncedAt);
        byId('liveStatus').title = '上次同步 ' + syncedAt + ' · 每 10 秒检查';
        return;
      }
      if (source) args.source_id = source;
      const targetView = wanted;
      args.view = views[targetView];
      if (revision) args.since = revision;
      const generation = binding && api.get().source_snapshot.generation;
      const baseline = observations.get(generation);
      if (baseline) { args.opened_generation = generation; args.opened_line = baseline.opened_line; }
      const data = await call('context_snapshot', args);
      if (started !== epoch) return;
      apply(data);failures = 0;
      loaded = data.kind === 'unbound' ? -1 : targetView;
      syncLoading();
      if (loaded >= 0 && byId('viewLoading').hidden) document.dispatchEvent(new Event('context-loaded'));
    } catch (error) {
      if (started !== epoch) return;
      byId('insightsView').removeAttribute('aria-busy');
      failures = Math.min(5, failures + 1);
      status('更新失败，保留上次数据：' + error.message, 'error');
      syncLoading('读取失败，点击「刷新」重试。');
      document.dispatchEvent(new CustomEvent('context-load-error', {detail:'读取失败，请重试。'}));
    } finally {
      busy = false;
      if (!stopped && (started !== epoch || (source !== allSessions && loaded >= 0 && wanted > loaded && !failures))) setTimeout(refresh, 0);
      else schedule();
    }
  }
  function sessionOption(row, current = false) {
    const date = new Date(row.modified / 1e6);
    const time = Number.isFinite(date.getTime()) ? date.toLocaleString('zh-CN', {
      month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false
    }) : '';
    const name = row.title || (current ? '当前聊天' : ['未命名聊天', time].filter(Boolean).join(' · '));
    const option = new Option((current ? '[本会话] ' : '') + name, current ? '' : row.source_id);
    option.title = [option.text, row.cwd, time].filter(Boolean).join('\n');
    return option;
  }
  async function loadSessions() {
    if (loadingSessions || !connected || stopped) return;
    loadingSessions = true;
    const notice = byId('liveSessionsError');
    try {
      const data = await call('context_sessions');
      if (stopped) return;
      const current = sidebar ? null : data.sessions.find(row => row.is_current) ||
        (!source && data.sessions.find(row => row.source_id === binding?.source_id));
      if (current) currentSource = current.source_id;
      const history = document.createElement('optgroup');
      const previous = picker.selectedOptions[0];
      const keepSelected = source && source !== allSessions && previous?.value === source &&
        !data.sessions.some(row => row.source_id === source);
      const selectedThread = keepSelected ? binding?.thread_id || binding?.session_id : null;
      if (keepSelected) history.append(previous);
      for (const row of data.sessions) {
        if (row !== current && !(sidebar && row.is_current) && (row.thread_id || row.session_id) !== selectedThread) {
          history.append(sessionOption(row));
        }
      }
      const currentOption = current ? sessionOption(current, true) : picker.options[0];
      picker.replaceChildren(new Option('所有会话 · Insights', allSessions));
      if (!sidebar) picker.prepend(currentOption);
      if (history.children.length) {
        history.label = `最近历史 (${history.children.length})`;
        picker.append(history);
      }
      picker.value = source || '';
      updatePickerTooltip();
      notice.hidden = true;
    } catch (error) {
      notice.textContent = '无法读取最近历史。点击「刷新」重试。';
      notice.hidden = false;
    } finally {
      loadingSessions = false;
      picker.disabled = false;
    }
  }
  function select(value, target = null) {
    window.ContextSnippet.close();
    document.dispatchEvent(new Event('context-source-change'));
    epoch++;source = value || (sidebar ? allSessions : null);revision = null;binding = null;fullTexts.clear();failures = 0;
    pendingTarget = target;
    loaded = -1;
    wanted = target ? (['occupancy', 'compaction'].includes(target.action) ? 2 : 0) :
      tabView(document.querySelector('.report-tabs [aria-selected="true"]').id);
    syncLoading();
    byId('locateNotice').hidden = true;
    chatInterval = 1500;
    picker.value = source || '';
    updatePickerTooltip();
    const overview = source === allSessions;
    backToInsights.hidden = overview || !overviewOrigin;
    document.body.dataset.insights = String(overview);
    const view = byId('insightsView');
    view.hidden = !overview;
    if (overview) view.setAttribute('aria-busy', 'true');
    else view.removeAttribute('aria-busy');
    byId('reportHeading').textContent = overview ? '会话汇总' : 'Context';
    if (overview && box.parentElement !== titleRow) titleRow.append(box);
    if (!overview && box.parentElement === titleRow) titleRow.after(box);
    insightControls.hidden = !overview;
    byId('insightsRangeControl').hidden = Boolean(meterDate);
    dateReset.hidden = !meterDate;
    if (meterDate) {
      dateReset.textContent = meterDate.slice(5).replace('-', '/') + ' ×';
      dateReset.setAttribute('aria-label', '清除单日筛选 ' + meterDate);
    }
    status(overview ? '正在汇总本地会话…' : source ? '正在读取所选会话…' : '正在定位当前聊天…', 'waiting');
    if (!busy) refresh();
  }
  function openInsightChat(row, action = 'session', hit = null) {
    const value = !sidebar && row.source_id === currentSource ? '' : row.source_id;
    if (value && !Array.from(picker.options).some(option => option.value === value)) picker.add(sessionOption(row));
    overviewOrigin = {id:row.source_id, top:window.scrollY, action};
    const anchor = hit || (action === 'occupancy' ? row.peak_occupancy : action === 'compaction' ? row.latest_compaction : null);
    select(value, {sourceId:row.source_id, action, anchor});
    window.scrollTo(0, 0);
    backToInsights.focus({preventScroll:true});
  }
  function selectMeterDate(day) {
    meterDate = day === meterDate ? null : day;
    select(allSessions);
  }
  api.setExpand(async (item, pre, button) => {
    if (!binding) return;
    const started = epoch;
    const key = binding.source_id + ':' + api.get().source_snapshot.generation + ':' + item.index;
    button.disabled = true;button.textContent = '读取中…';
    try {
      let value = fullTexts.get(key);
      if (!value) {
        value = await call('context_item', {source_id:binding.source_id, index:item.index,
          generation:api.get().source_snapshot.generation});
        if (value.kind !== 'item') throw Error('日志已不可用，请刷新。');
        if (started !== epoch) return;
        fullTexts.set(key, value);
        if (fullTexts.size > 20) fullTexts.delete(fullTexts.keys().next().value);
      }
      pre.textContent = value.text + (value.truncated ? '\n…（已截断至 256,000 字符）' : '');
      button.textContent = value.truncated ? '已读取截断原文（仅本机内存）' : '全文已读取（仅本机内存）';
    } catch (error) {pre.textContent = error.message;button.textContent = '重试';button.disabled = false;}
  });
  activity.useLive(async (options, generation) => {
    if (!binding) throw Error('正在定位聊天日志。');
    const args = {source_id: binding.source_id, generation};
    for (const [key, value] of Object.entries(options)) if (value != null) args[key] = value;
    const page = await call('context_activity', args);
    const expected = options.retry_line ? 'retries' : options.group && options.subject == null ? 'groups' : 'activity';
    if (page.kind !== expected) throw Error(options.anchor || options.retry_line ? '这条活动记录已变化，请返回重新定位。' : '日志已更新，请刷新面板。');
    return page;
  });
  api.setReplay(async (turn, after, generation) => {
    if (!binding) throw Error('正在定位聊天日志。');
    const page = await call('context_activity', {source_id:binding.source_id, generation, turn_id:turn, after_line:after});
    if (page.kind !== 'replay') throw Error('日志已发生变化，请刷新后重新选择轮次。');
    return page;
  });
  window.addEventListener('message', event => {
    if (event.source !== window.parent || (origin !== null && event.origin !== origin)) return;
    const message = event.data;
    if (!message || message.jsonrpc !== '2.0') return;
    const waiting = pending.get(message.id);
    if (waiting && ('result' in message || 'error' in message)) {
      if (origin === null) origin = event.origin;
      clearTimeout(waiting.timeout);pending.delete(message.id);
      if (message.error) waiting.reject(Error(message.error.message || '宿主接口错误'));
      else waiting.resolve(message.result);
    } else if (message.method === 'ui/notifications/host-context-changed') {
      applyTheme(message.params);
    } else if (message.method === 'ui/resource-teardown') {
      stopped = true;clearTimeout(timer);
      activity.setClock(false);
      if ('id' in message) post({jsonrpc:'2.0', id:message.id, result:{}});
    }
  });
  byId('livePause').onclick = () => {
    paused = !paused;
    document.body.dataset.paused = String(paused);
    byId('livePause').textContent = paused ? '恢复更新' : '暂停更新';
    byId('livePause').setAttribute('aria-pressed', String(paused));
    if (paused) {clearTimeout(timer);status('更新已暂停', document.body.dataset.panelState);}
    else refresh();
  };
  byId('liveRefresh').onclick = () => {refresh();loadSessions();};
  let fleetKey = null, fleetBusy = false;
  async function loadFleet(sid) {
    if (!connected || fleetBusy || !sid || source === allSessions) return;
    fleetBusy = true;
    try {
      const data = await call('context_fleet', {source_id: sid});
      if (binding?.source_id === sid) {
        fleetKey = sid;
        api.renderFleet(data, targetSid => {
          if (!targetSid) return;
          if (!Array.from(picker.options).some(o => o.value === targetSid)) {
            const member = data.members?.find(m => m.source_id === targetSid);
            picker.add(new Option('[子代理] ' + (member?.role || 'subagent'), targetSid));
          }
          select(targetSid);
        });
      }
    } catch {
      // Optional fleet view; never disrupt main live polling
    } finally {
      fleetBusy = false;
    }
  }

  const ALERT_STORAGE = 'cclite_alert_cfg_v1';
  const ALERT_COOLDOWN_MS = 180_000;
  const defaultAlertCfg = {idleOn:true, idleSec:180, winOn:true, winPct:80, cacheOn:true, cachePp:20, failOn:true, failCount:3, sound:false};
  let alertCfg = {...defaultAlertCfg};
  try {
    const saved = JSON.parse(localStorage.getItem(ALERT_STORAGE) || 'null');
    if (saved && typeof saved === 'object') alertCfg = {...defaultAlertCfg, ...saved};
  } catch {}
  const alertCooldowns = new Map();
  const alertHistory = [];
  let activeAlertAction = null;

  function playAlertTone() {
    if (!alertCfg.sound) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx(), osc = ctx.createOscillator(), gain = ctx.createGain();
      osc.type = 'sine'; osc.frequency.setValueAtTime(660, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(880, ctx.currentTime + 0.14);
      gain.gain.setValueAtTime(0.04, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.25);
      osc.connect(gain); gain.connect(ctx.destination);
      osc.start(); osc.stop(ctx.currentTime + 0.26);
    } catch {}
  }

  function renderAlertHistory() {
    const host = byId('alertHistoryList');
    if (!host) return;
    host.replaceChildren();
    if (!alertHistory.length) {
      const li = document.createElement('li');
      li.className = 'meta'; li.textContent = '本次打开面板暂无提醒记录。';
      host.append(li);
      return;
    }
    for (const item of alertHistory) {
      const li = document.createElement('li');
      const copy = document.createElement('span');
      copy.textContent = `[${item.time}] ${item.text}`;
      li.append(copy);
      if (item.action) {
        const btn = document.createElement('button');
        btn.type = 'button'; btn.className = 'diagnostic-link'; btn.textContent = '定位';
        btn.onclick = () => { alertsDialog.close(); item.action(); };
        li.append(btn);
      }
      host.append(li);
    }
  }

  function raiseAlert(code, level, text, action) {
    const now = Date.now(), last = alertCooldowns.get(code) || 0;
    if (now - last < ALERT_COOLDOWN_MS) return;
    alertCooldowns.set(code, now);
    const stamp = new Date(now).toLocaleTimeString('zh-CN', {hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false});
    alertHistory.unshift({code, level, text, time: stamp, action});
    if (alertHistory.length > 10) alertHistory.length = 10;
    const banner = byId('liveAlertBanner');
    banner.dataset.level = level;
    byId('liveAlertText').textContent = text;
    activeAlertAction = action || null;
    byId('liveAlertLocate').hidden = !action;
    banner.hidden = false;
    byId('liveAlertsBtn').classList.add('has-alert');
    renderAlertHistory();
    playAlertTone();
  }

  function evaluateAlerts(rep, observation) {
    if (!rep || rep.path === 'unbound' || source === allSessions) return;
    const s = rep.summary || {}, act = rep.activity || {};
    if (alertCfg.winOn && s.current_window > 0 && s.current_input != null) {
      const pct = 100 * s.current_input / s.current_window;
      if (pct >= alertCfg.winPct) {
        raiseAlert('window', pct >= 90 ? 'danger' : 'warn',
          `上下文占用已达 ${pct.toFixed(1)}%（阈值 ${alertCfg.winPct}%），建议提前整理或压缩。`,
          () => api.selectTab(byId('overviewTab')));
      }
    }
    if (alertCfg.failOn && observation && observation.failures >= alertCfg.failCount) {
      raiseAlert('failures', 'danger',
        `本次打开面板后新增工具失败 ${observation.failures} 次（阈值 ${alertCfg.failCount} 次）。`,
        () => byId('newFailures')?.click());
    }
    if (alertCfg.idleOn && act.running && act.last_activity_at) {
      const idleSec = (Date.now() - Date.parse(act.last_activity_at)) / 1000;
      if (Number.isFinite(idleSec) && idleSec >= alertCfg.idleSec) {
        raiseAlert('idle', 'warn',
          `当前轮次已静默约 ${Math.round(idleSec)} 秒（阈值 ${alertCfg.idleSec} 秒），请检查待返回工具。`,
          () => api.selectTab(byId('activityTab')));
      }
    }
    if (alertCfg.cacheOn && Array.isArray(rep.requests) && rep.requests.length >= 2) {
      const ord = rep.requests.filter(r => !r.compaction && r.input_tokens > 0 && r.usage?.cached_input_tokens != null);
      if (ord.length >= 2) {
        const prev = ord[ord.length - 2], cur = ord[ord.length - 1];
        if (prev.model && prev.model === cur.model && prev.window === cur.window) {
          const dropPp = 100 * (prev.usage.cached_input_tokens / prev.input_tokens - cur.usage.cached_input_tokens / cur.input_tokens);
          if (dropPp >= alertCfg.cachePp) {
            raiseAlert('cache:' + cur.step, 'warn',
              `R${prev.step} → R${cur.step} 缓存命中率下降 ${dropPp.toFixed(1)} 个百分点（阈值 ${alertCfg.cachePp} pp）。`,
              () => { api.selectTab(byId('timelineTab')); byId('cacheIncidents').open = true; });
          }
        }
      }
    }
  }

  const alertsDialog = document.createElement('dialog');
  alertsDialog.id = 'alertsDialog';
  alertsDialog.setAttribute('aria-labelledby', 'alertsTitle');
  alertsDialog.innerHTML = `<h2 id="alertsTitle">主动异常提醒（纯本地 · 3 分钟冷却）</h2>
    <div class="alert-rules">
      <label class="alert-rule"><span><input type="checkbox" id="alIdleOn"> 轮次运行静默超时</span><span>≥ <input type="number" id="alIdleSec" min="15" max="3600" step="15"> 秒</span></label>
      <label class="alert-rule"><span><input type="checkbox" id="alWinOn"> 上下文窗口警戒线</span><span>≥ <input type="number" id="alWinPct" min="30" max="99" step="5"> %</span></label>
      <label class="alert-rule"><span><input type="checkbox" id="alCacheOn"> 同模型缓存命中率突降</span><span>≥ <input type="number" id="alCachePp" min="5" max="95" step="5"> pp</span></label>
      <label class="alert-rule"><span><input type="checkbox" id="alFailOn"> 本次打开后新增工具失败</span><span>≥ <input type="number" id="alFailCount" min="1" max="50" step="1"> 次</span></label>
      <label class="alert-rule"><span><input type="checkbox" id="alSound"> 触发时播放柔和提示音（Web Audio 本地合成）</span></label>
    </div>
    <div class="compact-rx-head"><strong>最近提醒</strong><button type="button" id="alClearHistory">清空记录</button></div>
    <ul id="alertHistoryList" class="alert-history"></ul>
    <div class="toolbar"><button type="button" id="alSaveBtn">保存设置</button><button type="button" id="alCloseBtn">关闭</button></div>`;
  document.body.append(alertsDialog);
  function syncAlertInputs() {
    byId('alIdleOn').checked = !!alertCfg.idleOn; byId('alIdleSec').value = alertCfg.idleSec;
    byId('alWinOn').checked = !!alertCfg.winOn; byId('alWinPct').value = alertCfg.winPct;
    byId('alCacheOn').checked = !!alertCfg.cacheOn; byId('alCachePp').value = alertCfg.cachePp;
    byId('alFailOn').checked = !!alertCfg.failOn; byId('alFailCount').value = alertCfg.failCount;
    byId('alSound').checked = !!alertCfg.sound;
    renderAlertHistory();
  }
  byId('liveAlertsBtn').onclick = () => {
    if (document.querySelector('dialog[open]') && !alertsDialog.open) return;
    syncAlertInputs();
    if (!alertsDialog.open) alertsDialog.showModal();
    byId('alCloseBtn').focus();
  };
  byId('alSaveBtn').onclick = () => {
    alertCfg = {
      idleOn: byId('alIdleOn').checked, idleSec: Math.max(15, Number(byId('alIdleSec').value) || 180),
      winOn: byId('alWinOn').checked, winPct: Math.max(30, Math.min(99, Number(byId('alWinPct').value) || 80)),
      cacheOn: byId('alCacheOn').checked, cachePp: Math.max(5, Math.min(95, Number(byId('alCachePp').value) || 20)),
      failOn: byId('alFailOn').checked, failCount: Math.max(1, Number(byId('alFailCount').value) || 3),
      sound: byId('alSound').checked,
    };
    try { localStorage.setItem(ALERT_STORAGE, JSON.stringify(alertCfg)); } catch {}
    alertsDialog.close();
  };
  byId('alClearHistory').onclick = () => { alertHistory.length = 0; alertCooldowns.clear(); byId('liveAlertsBtn').classList.remove('has-alert'); renderAlertHistory(); };
  byId('alCloseBtn').onclick = () => alertsDialog.close();
  byId('liveAlertLocate').onclick = () => { byId('liveAlertBanner').hidden = true; activeAlertAction?.(); };
  byId('liveAlertDismiss').onclick = () => { byId('liveAlertBanner').hidden = true; };
  const updateDialog = document.createElement('dialog');
  updateDialog.id = 'updateDialog';
  updateDialog.setAttribute('aria-labelledby', 'updateTitle');
  updateDialog.innerHTML = `<h2 id="updateTitle">版本与在线更新</h2>
    <dl class="reading-grid" id="updateMeta">
      <div><dt>当前版本</dt><dd id="updateCurrent"></dd></div>
      <div><dt>最新版本</dt><dd id="updateLatest">—</dd></div>
      <div><dt>发布时间</dt><dd id="updatePublished">—</dd></div>
      <div><dt>校验机制</dt><dd>GitHub 白名单 · 双重 SHA-256 · 失败自动回滚</dd></div>
    </dl>
    <p id="updateStatus" role="status" class="small">默认零后台联网，仅在手动点击时检查 GitHub Releases。</p>
    <pre id="updateNotes" class="replay-detail update-notes" hidden></pre>
    <p class="small">发布页：<code id="updateRepoUrl">https://github.com/moxi9997/codex-context-lite/releases</code></p>
    <div class="toolbar">
      <button type="button" id="updateCheckBtn">检查更新</button>
      <button type="button" id="updateApplyBtn" hidden disabled>一键更新</button>
      <button type="button" id="updateCloseBtn">关闭</button>
    </div>`;
  document.body.append(updateDialog);
  byId('updateCurrent').textContent = 'v' + document.documentElement.dataset.version;
  let updateBusy = false;
  async function runUpdateCheck() {
    if (updateBusy || !connected) return;
    updateBusy = true;
    const checkBtn = byId('updateCheckBtn'), applyBtn = byId('updateApplyBtn');
    checkBtn.disabled = true; applyBtn.disabled = true;
    byId('updateStatus').textContent = '正在检查 GitHub Releases…';
    try {
      const res = await call('context_update_check', {});
      byId('updateCurrent').textContent = 'v' + (res.current_version || document.documentElement.dataset.version);
      if (res.releases_url) byId('updateRepoUrl').textContent = res.releases_url;
      if (!res.ok) {
        byId('updateLatest').textContent = '检查失败';
        byId('updatePublished').textContent = '—';
        byId('updateNotes').hidden = true;
        applyBtn.hidden = true;
        byId('updateStatus').textContent = res.error || '检查更新失败，请稍后重试。';
      } else {
        byId('updateLatest').textContent = res.latest_version ? 'v' + res.latest_version : '—';
        byId('updatePublished').textContent = res.published_at ? String(res.published_at).slice(0, 10) : '—';
        const notes = (res.notes || '').trim();
        byId('updateNotes').textContent = notes;
        byId('updateNotes').hidden = !notes;
        if (res.has_update) {
          byId('panelVersion').classList.add('has-update');
          applyBtn.hidden = !res.can_auto_apply;
          applyBtn.disabled = !res.can_auto_apply;
          byId('updateStatus').textContent = res.can_auto_apply
            ? `发现新版本 v${res.latest_version}，可点击「一键更新」（完成后重启 Codex 生效）。`
            : `发现新版本 v${res.latest_version}，请从上方发布页手动下载安装包。`;
        } else {
          byId('panelVersion').classList.remove('has-update');
          applyBtn.hidden = true;
          byId('updateStatus').textContent = `当前已是最新版本 v${res.current_version}。`;
        }
      }
    } catch (error) {
      byId('updateStatus').textContent = '检查更新失败：' + error.message;
    } finally {
      updateBusy = false; checkBtn.disabled = false;
    }
  }
  async function runUpdateApply() {
    if (updateBusy || !connected) return;
    updateBusy = true;
    const checkBtn = byId('updateCheckBtn'), applyBtn = byId('updateApplyBtn');
    checkBtn.disabled = true; applyBtn.disabled = true;
    byId('updateStatus').textContent = '正在下载更新包并校验 SHA-256…';
    try {
      const res = await call('context_update_apply', {});
      if (!res.ok) {
        byId('updateStatus').textContent = res.error || '更新失败，已自动回滚。';
        applyBtn.disabled = false;
      } else {
        applyBtn.hidden = true;
        byId('panelVersion').classList.remove('has-update');
        byId('updateStatus').textContent = res.message || '更新完成，请重启 Codex 使新版生效。';
      }
    } catch (error) {
      byId('updateStatus').textContent = '更新失败：' + error.message;
      applyBtn.disabled = false;
    } finally {
      updateBusy = false; checkBtn.disabled = false;
    }
  }
  byId('panelVersion').onclick = () => {
    if (document.querySelector('dialog[open]') && !updateDialog.open) return;
    if (!updateDialog.open) updateDialog.showModal();
    byId('updateCheckBtn').focus();
    if (connected) runUpdateCheck();
  };
  byId('updateCheckBtn').onclick = runUpdateCheck;
  byId('updateApplyBtn').onclick = runUpdateApply;
  byId('updateCloseBtn').onclick = () => updateDialog.close();
  picker.onchange = () => select(picker.value);
  backToInsights.onclick = () => select(allSessions);
  range.onchange = () => selectMeterDate(null);
  dateReset.onclick = () => {
    selectMeterDate(null);
    range.focus();
  };
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      clearTimeout(timer);
      activity.setClock(false);
    }
    else {
      loadSessions();
      if (!paused) refresh();
    }
  });
  window.addEventListener('pagehide', () => {
    stopped = true;clearTimeout(timer);
    activity.setClock(false);
  });
  if (window.parent === window) {
    status('这是 Codex 内嵌面板资源，请在支持 MCP Apps 的客户端中打开插件 Context 入口。', 'unbound');
    return;
  }
  rpc('ui/initialize', {
    protocolVersion:'2026-01-26', appInfo:{name:'codex-context-lite', version:document.documentElement.dataset.version},
    appCapabilities:{availableDisplayModes:sidebar ? ['fullscreen'] : ['inline','fullscreen']}
  }).then(result => {
    connected = true;applyTheme(result.hostContext);
    if (result.hostCapabilities?.downloadFile) {
      window.ContextSnippet.setDownload((filename, text) => rpc('ui/download-file', {contents:[
        {type:'resource', resource:{uri:'file:///' + filename, mimeType:'text/html', text}}
      ]}));
    }
    post({jsonrpc:'2.0', method:'ui/notifications/initialized', params:{}});
    if (sidebar) select(allSessions);
    else refresh();
    loadSessions();
  }).catch(error => status('无法连接原生面板：' + error.message, 'error'));
})();
