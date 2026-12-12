(() => {
  'use strict';
  const $ = id => document.getElementById(id), dialog = $('findDialog'), query = $('findQuery');
  const shortcutsDialog = $('shortcutsDialog'), exportDialog = $('redactedExportDialog');
  const insights = () => document.body.dataset.insights === 'true';
  const api = () => window.ContextReport;

  function glow(node) {
    if (!node || !node.classList) return;
    node.classList.remove('jump-glow');
    void node.offsetWidth;
    node.classList.add('jump-glow');
    clearTimeout(node._glowTimer);
    node._glowTimer = setTimeout(() => node.classList.remove('jump-glow'), 1500);
  }
  window.ContextGlow = glow;

  const sections = [
    ['会话体检','overviewTab','healthCard','诊断入口'],
    ['子代理编队','overviewTab','fleetCard','诊断入口'],
    ['冷启动税与 MCP','overviewTab','coldStartCard','诊断入口'],
    ['推理占比分析','overviewTab','reasoningCard','诊断入口'],
    ['文件活动检查器','overviewTab','fileInspectorCard','诊断入口'],
    ['失败与重试','activityTab','activityFilters','诊断入口'],
    ['目标窗口','timelineTab','capacity','诊断入口'],
    ['四轨耗时','timelineTab','phaseTrace','诊断入口'],
    ['缓存命中变化','timelineTab','cacheIncidents','诊断入口'],
    ['摘要试算','timelineTab','trimOutput','诊断入口'],
    ['选区分析','timelineTab','rangeAnalysis','诊断入口'],
    ['工具输出驻留','overviewTab','residencyCard','诊断入口'],
    ['实时流','activityTab',null,'会话视图'],
    ['概览','overviewTab',null,'会话视图'],
    ['时间线','timelineTab',null,'会话视图'],
    ['浏览器','browserTab',null,'会话视图'],
    ['事件','eventsTab',null,'会话视图'],
    ['导出脱敏复盘',null,'action:export','快捷操作'],
    ['切换中文 / English',null,'action:lang','快捷操作'],
    ['切换浅色/深色主题',null,'action:theme','快捷操作'],
    ['键盘快捷键速查',null,'action:shortcuts','快捷操作'],
  ];
  const globalSections = [
    ['阶段 A/B 对照',null,'taskCompare','汇总视图'],
    ['会话排行',null,'insightsSessionCard','汇总视图'],
    ['两周对比',null,'insightsPeriods','汇总视图'],
    ['活动热力图',null,'insightsTrends','汇总视图'],
    ['导出脱敏复盘',null,'action:export','快捷操作'],
    ['切换中文 / English',null,'action:lang','快捷操作'],
    ['切换浅色/深色主题',null,'action:theme','快捷操作'],
    ['键盘快捷键速查',null,'action:shortcuts','快捷操作'],
  ];

  let origin, previous, pending, staged = false, completed = false;
  let activeIndex = -1, flatRows = [], flatButtons = [], recentNames = [];
  const close = () => { if (dialog.open) dialog.close(); };
  const setStatus = text => { $('findStatus').textContent = text; };
  $('findKey').textContent = /Mac|iPad|iPhone/.test(navigator.platform) ? '⌘ K' : 'Ctrl K';

  function redactClient(text) {
    let s = String(text ?? '');
    s = s.replace(/\/Users\/[^/\s"'`<>|]+/g, '/Users/<user>');
    s = s.replace(/\/home\/[^/\s"'`<>|]+/g, '/home/<user>');
    s = s.replace(/\b([A-Za-z]):\\Users\\[^\\\s"'`<>|]+/g, '$1:\\Users\\<user>');
    s = s.replace(/\b([A-Za-z]):\/Users\/[^/\s"'`<>|]+/g, '$1:/Users/<user>');
    s = s.replace(/\b(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}/gi, '$1<redacted>');
    s = s.replace(/\b((?:api[_-]?key|access[_-]?token|auth[_-]?token|secret[_-]?key|password)\s*[=:]\s*["']?)[^\s"'&;,]{8,}/gi, '$1<redacted>');
    s = s.replace(/\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9_]{16,}|xox[baprs]-[A-Za-z0-9-]{12,}|AKIA[0-9A-Z]{16})\b/g, '<redacted-key>');
    s = s.replace(/\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g, '<redacted-email>');
    return s;
  }

  function fmtNum(v) { return Number.isFinite(v) ? v.toLocaleString('en-US') : '—'; }
  function buildMarkdown(mask) {
    const out = [];
    if (insights()) {
      const r = window.ContextInsights?.get?.();
      if (!r) return '# Codex Context Lite · Insights\n\n暂无数据。';
      const t = r.totals || {};
      const range = r.period ? `${r.period.start} ~ ${r.period.end}` : r.days ? `最近 ${r.days} 天` : '全部本地会话';
      out.push('# Codex Context Lite · 会话汇总复盘', '', `- 范围：${range}`,
        `- 会话数：${fmtNum(r.session_count)}（含计量 ${fmtNum(r.metered)}）`,
        `- 总处理 Token：${fmtNum(t.total_tokens)}（输入 ${fmtNum(t.input_tokens)} · 缓存 ${fmtNum(t.cached_input_tokens)} · 输出 ${fmtNum(t.output_tokens)}）`,
        `- 缓存命中率：${Number.isFinite(r.cache_hit_rate) ? (r.cache_hit_rate * 100).toFixed(2) + '%' : '—'}`,
        `- 工具调用 / 压缩：${fmtNum(r.tool_calls)} / ${fmtNum(r.compactions)}`);
      if (r.economy) {
        const e = r.economy, sym = e.currency === 'CNY' ? '¥' : '$', rate = e.currency === 'CNY' ? (e.cny_rate || 7.2) : 1;
        out.push(`- 参考消费（估算）：${sym}${(e.cost_usd * rate).toFixed(2)} · 缓存省钱 ${sym}${(e.cache_savings_usd * rate).toFixed(2)} · 预算进度 ${e.budget_pct}%`);
      }
      if (r.comparison?.previous && r.comparison?.current) {
        const p = r.comparison.previous, c = r.comparison.current;
        out.push('', '## 周期环比（两周对比）', '', '| 周期 | 日期 | 普通请求 | 均值未缓存/请求 | 正文速度 |', '| --- | --- | ---: | ---: | ---: |',
          `| 上期 | ${p.start} ~ ${p.end} | ${fmtNum(p.requests)} | ${p.average_uncached != null ? fmtNum(Math.round(p.average_uncached)) : '—'} | ${p.output_speed?.tokens_per_second != null ? p.output_speed.tokens_per_second.toFixed(1) + ' tok/s' : '—'} |`,
          `| 本期 | ${c.start} ~ ${c.end} | ${fmtNum(c.requests)} | ${c.average_uncached != null ? fmtNum(Math.round(c.average_uncached)) : '—'} | ${c.output_speed?.tokens_per_second != null ? c.output_speed.tokens_per_second.toFixed(1) + ' tok/s' : '—'} |`);
      }
      if (r.model_usage?.length) {
        out.push('', '## 模型效率排行', '', '| 模型 | 普通请求 | 未缓存输入 | 输出 Token | 回复速度 |', '| --- | ---: | ---: | ---: | ---: |');
        for (const m of r.model_usage) {
          out.push(`| ${m.model || '模型未知'} | ${fmtNum(m.requests)} | ${fmtNum(m.uncached_input_tokens)} | ${fmtNum(m.output_tokens)} | ${m.output_speed?.tokens_per_second != null ? m.output_speed.tokens_per_second.toFixed(1) + ' tok/s' : '—'} |`);
        }
      }
      if (r.projects?.length) {
        out.push('', '## 项目用量（Top 8）', '', '| 项目 | 会话 | 处理 Token |', '| --- | ---: | ---: |');
        for (const p of r.projects.slice(0, 8)) out.push(`| ${p.cwd || '未记录目录'} | ${fmtNum(p.session_count)} | ${fmtNum(p.totals?.total_tokens)} |`);
      }
      if (r.tool_ranking?.length) {
        out.push('', '## 工具排行（Top 8）', '', '| 工具 | 涉及会话 | 调用次数 |', '| --- | ---: | ---: |');
        for (const row of r.tool_ranking.slice(0, 8)) out.push(`| ${row.name} | ${fmtNum(row.sessions)} | ${fmtNum(row.calls)} |`);
      }
      if (r.sessions?.length) {
        const top = [...r.sessions].sort((a, b) => (b.totals?.total_tokens || 0) - (a.totals?.total_tokens || 0)).slice(0, 10);
        out.push('', '## 高消耗会话（Top 10）', '', '| 标题 | 目录 | 处理 Token | 轮次 / 压缩 |', '| --- | --- | ---: | ---: |');
        for (const s of top) out.push(`| ${s.title || '未命名聊天'} | ${s.cwd || '—'} | ${fmtNum(s.totals?.total_tokens)} | ${fmtNum(s.turns)} / ${fmtNum(s.compactions)} |`);
      }
    } else {
      const r = api()?.get?.();
      if (!r || r.path === 'unbound') return '# Codex Context Lite · 会话复盘\n\n当前面板尚未绑定会话。';
      const s = r.summary || {}, t = s.totals || {}, peak = s.peak || {}, h = r.health;
      const hit = Number.isFinite(s.cache_hit_rate) ? (s.cache_hit_rate * 100).toFixed(2) + '%' : '—';
      const occ = (Number.isFinite(s.current_input) && s.current_window > 0) ? (100 * s.current_input / s.current_window).toFixed(1) + '%' : '—';
      out.push('# Codex Context Lite · 会话复盘', '',
        `- 会话路径：${r.path || '—'}`,
        `- 工作目录：${r.meta?.cwd || '—'}`,
        `- 轮次 / 请求 / 压缩：${fmtNum(s.turns)} / ${fmtNum(s.requests)} / ${fmtNum(s.compactions)}`,
        `- 总处理 Token：${fmtNum(t.total_tokens)}（输入 ${fmtNum(t.input_tokens)} · 已缓存 ${fmtNum(t.cached_input_tokens)} · 输出 ${fmtNum(t.output_tokens)}）`,
        `- 缓存命中率：${hit} · 当前占用：${occ}（${fmtNum(s.current_input)} / ${fmtNum(s.current_window)}）`,
        `- 历史峰值：${fmtNum(peak.input_tokens)} / ${fmtNum(peak.window)} · 回复均速：${Number.isFinite(s.output_speed?.tokens_per_second) ? s.output_speed.tokens_per_second.toFixed(1) + ' tok/s' : '—'}`);
      if (h) {
        out.push('', `## 会话体检（${h.grade} · ${h.score}/100 · ${h.label}，启发式非官方指标）`, '');
        for (const d of h.dimensions || []) out.push(`- ${d.label}：${d.score}/${d.max}（${d.detail}）`);
        if (h.findings?.length) {
          out.push('', '### 关键发现');
          for (const f of h.findings) out.push(`- [${f.severity}] ${f.title} — ${f.detail}`);
        }
        if (h.smart_compact_cmd) out.push('', '### 建议 /compact 指令', '', '```text', h.smart_compact_cmd, '```');
      }
      const topRes = r.tool_residency?.top || [];
      if (topRes.length) {
        out.push('', '## 工具输出驻留 Top 5（≈ estimate）', '', '| 工具 | 行号 | 单份估算 | 可见请求数 | 驻留量 |', '| --- | ---: | ---: | ---: | ---: |');
        for (const row of topRes.slice(0, 5)) out.push(`| ${row.tool} | L${row.line} | ≈${fmtNum(row.size_estimate)} | ${fmtNum(row.requests)} | ≈${fmtNum(row.token_requests_estimate)} |`);
      }
    }
    const text = out.join('\n') + '\n';
    return mask ? redactClient(text) : text;
  }

  function refreshExportPreview() {
    $('redactedExportPreview').value = buildMarkdown($('redactedExportMask').checked);
    $('redactedExportStatus').textContent = '';
  }
  function openExportDialog() {
    if (!exportDialog) return;
    if (document.querySelector('dialog[open]') && !exportDialog.open) return;
    refreshExportPreview();
    if (!exportDialog.open) exportDialog.showModal();
    $('redactedExportCopy').focus();
  }
  $('exportMd')?.addEventListener('click', openExportDialog);
  $('redactedExportMask')?.addEventListener('change', refreshExportPreview);
  $('redactedExportClose')?.addEventListener('click', () => exportDialog?.close());
  $('redactedExportCopy')?.addEventListener('click', async () => {
    const btn = $('redactedExportCopy'), text = $('redactedExportPreview').value;
    try {
      await navigator.clipboard.writeText(text);
      btn.textContent = '✓ 已复制'; btn.classList.add('copied-ok');
      $('redactedExportStatus').textContent = '已复制到剪贴板。';
      setTimeout(() => { btn.textContent = '复制 Markdown'; btn.classList.remove('copied-ok'); }, 1800);
    } catch {
      $('redactedExportPreview').focus(); $('redactedExportPreview').select();
      $('redactedExportStatus').textContent = '当前环境限制自动剪贴板，已全选文本，请按 Ctrl/⌘+C 复制。';
    }
  });
  $('redactedExportSave')?.addEventListener('click', () => {
    const blob = new Blob([$('redactedExportPreview').value], {type: 'text/markdown;charset=utf-8'});
    const url = URL.createObjectURL(blob), a = document.createElement('a');
    a.href = url; a.download = (insights() ? 'codex-insights-review' : 'codex-session-review') + '.md';
    a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    $('redactedExportStatus').textContent = '已触发下载 ' + a.download;
  });

  function openShortcuts() {
    if (!shortcutsDialog) return;
    if (shortcutsDialog.open) { shortcutsDialog.close(); return; }
    if (document.querySelector('dialog[open]')) return;
    shortcutsDialog.showModal();
    $('shortcutsClose').focus();
  }
  $('shortcutsOpen')?.addEventListener('click', openShortcuts);
  $('shortcutsClose')?.addEventListener('click', () => shortcutsDialog?.close());

  function fuzzyMatch(text, needle) {
    if (!needle) return {ok: true, indices: []};
    const low = text.toLowerCase(), sub = low.indexOf(needle);
    if (sub >= 0) return {ok: true, indices: Array.from({length: needle.length}, (_, i) => sub + i)};
    const indices = [];
    let pos = 0;
    for (const ch of needle) {
      const idx = low.indexOf(ch, pos);
      if (idx < 0) return {ok: false, indices: []};
      indices.push(idx);
      pos = idx + 1;
    }
    return {ok: true, indices};
  }

  function highlightLabel(button, text, indices) {
    button.replaceChildren();
    if (!indices.length) { button.textContent = text; return; }
    const set = new Set(indices);
    let buf = '', marking = false;
    const flush = () => {
      if (!buf) return;
      if (marking) { const m = document.createElement('mark'); m.textContent = buf; button.append(m); }
      else button.append(document.createTextNode(buf));
      buf = '';
    };
    for (let i = 0; i < text.length; i++) {
      const m = set.has(i);
      if (m !== marking) { flush(); marking = m; }
      buf += text[i];
    }
    flush();
  }

  function catalog() { return insights() ? globalSections : sections; }
  function matches() {
    const q = query.value.trim().toLowerCase();
    return catalog().map(row => ({row, match: fuzzyMatch(row[0], q)})).filter(x => x.match.ok);
  }
  function setActive(index) {
    if (!flatButtons.length) { activeIndex = -1; return; }
    activeIndex = ((index % flatButtons.length) + flatButtons.length) % flatButtons.length;
    flatButtons.forEach((b, i) => b.classList.toggle('is-active', i === activeIndex));
    flatButtons[activeIndex]?.scrollIntoView({block: 'nearest'});
  }
  function options() {
    const host = $('findOptions');
    host.replaceChildren();
    flatRows = []; flatButtons = []; activeIndex = -1;
    const q = query.value.trim().toLowerCase();
    const matched = matches();
    const groups = new Map();
    if (!q && recentNames.length) {
      const recents = recentNames.map(name => matched.find(x => x.row[0] === name)).filter(Boolean);
      if (recents.length) groups.set('最近常用', recents);
    }
    for (const item of matched) {
      const g = item.row[3] || '功能';
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(item);
    }
    for (const [groupName, items] of groups) {
      const block = document.createElement('div');
      block.dataset.group = groupName;
      const heading = document.createElement('p');
      heading.className = 'find-group-title'; heading.textContent = groupName;
      const list = document.createElement('div');
      list.className = 'find-group-list';
      for (const {row, match} of items) {
        const button = document.createElement('button');
        button.type = 'button';
        button.dataset.group = groupName;
        highlightLabel(button, row[0], match.indices);
        const idx = flatRows.length;
        button.onclick = () => jump(row);
        button.onpointerenter = () => setActive(idx);
        flatRows.push(row); flatButtons.push(button);
        list.append(button);
      }
      block.append(heading, list);
      host.append(block);
    }
    if (flatButtons.length && q) setActive(0);
    setStatus('');
  }
  function open() {
    if (document.querySelector('dialog[open]') && !dialog.open) return;
    if (!dialog.open) {
      origin = insights() ? {top:window.scrollY, focus:document.activeElement,
        taskMode:$('taskMode').value, taskOpen:$('taskCompare').open} : api().navigationState();
      query.placeholder = insights() ? '阶段 A/B 对照、活动热力图、脱敏复盘' : 'R1732、L12914、R1720–R1734、会话体检';
      origin.unbound = api()?.get().path === 'unbound' || api()?.hasBinding?.() === false;
      staged = completed = false; query.value = ''; options(); dialog.showModal();
    }
    query.focus(); query.select();
  }
  function remember() { completed = true; previous = origin; $('findBack').hidden = !previous; }
  function recordRecent(name) { recentNames = [name, ...recentNames.filter(x => x !== name)].slice(0, 3); }
  function focusSection(id) {
    const node = $(id);
    if (!node || node.hidden) return false;
    if (node.tagName === 'DETAILS') node.open = true;
    if (id === 'capacity') api().prepareCapacity();
    const focus = node.querySelector('summary,button,input,select') || node;
    if (!focus.matches('summary,button,input,select,[tabindex]')) focus.tabIndex = -1;
    focus.focus({preventScroll:true}); node.scrollIntoView({block:'nearest'});
    glow(node);
    return true;
  }
  function visibleSection(row) {
    if (typeof row[2] === 'string' && row[2].startsWith('action:')) {
      const action = row[2].slice(7);
      if (action === 'export') openExportDialog();
      else if (action === 'lang') window.ContextI18n?.toggle();
      else if (action === 'theme') $('theme')?.click();
      else if (action === 'shortcuts') openShortcuts();
      return;
    }
    if (row[1]) api().selectTab($(row[1]));
    if (row[0] === '失败与重试') {
      $('activityFailuresCard').click(); document.querySelector('#activityFilters [data-filter="failure"]').focus();
    } else if (row[2]) {
      focusSection(row[2]);
      if (row[2] === 'taskCompare') { $('taskMode').value = 'phase'; $('taskMode').dispatchEvent(new Event('change')); }
    }
    else if (row[1]) $(row[1]).focus();
  }
  function jump(row) {
    recordRecent(row[0]);
    if (typeof row[2] === 'string' && row[2].startsWith('action:')) {
      completed = true; close(); visibleSection(row); return;
    }
    if (insights() && $(row[2])?.hidden) { setStatus('当前范围没有该视图的数据。'); return; }
    if (row[1] && row[1] !== 'activityTab') {
      stage(row[1], () => { remember(); close(); visibleSection(row); });
    } else { remember(); close(); visibleSection(row); }
  }
  function stage(tab, action) {
    if (document.body.dataset.panelState === 'unbound') { setStatus('当前面板未绑定会话。'); return; }
    const ready = () => {
      const r = api().get();
      return (!api().hasBinding || api().hasBinding()) && r.path !== 'unbound' && r.view !== 'activity' && (tab !== 'browserTab' || r.view !== 'history');
    };
    if (ready()) { action(); return; }
    staged = true; pending = {ready, action}; setStatus('正在读取当前会话的历史…');
    api().selectTab($(tab));
  }
  document.addEventListener('context-loaded', () => {
    if (pending && pending.ready()) { const {action} = pending; pending = null; action(); }
  });
  document.addEventListener('context-load-error', event => {
    if (!pending) return;
    pending = null; setStatus(event.detail || '读取失败，请重试。');
  });
  document.addEventListener('context-source-change', () => {
    if (pending && origin?.unbound && api()?.get().path !== 'unbound') { origin.unbound = false; return; }
    pending = origin = previous = null; $('findBack').hidden = true; close();
  });
  $('findOpen').onclick = open;
  $('findClose').onclick = close;
  dialog.addEventListener('close', () => {
    if (document.activeElement === query) query.blur();
    if (staged && origin && !completed) api()?.restoreNavigation(origin);
    else if (!completed && origin?.focus?.isConnected) origin.focus.focus({preventScroll: true});
    pending = null;
  });
  $('findBack').onclick = () => {
    const saved = previous; previous = null; $('findBack').hidden = true;
    if (!saved) return;
    if (saved.tab) api().restoreNavigation(saved);
    else {
      $('taskCompare').open = saved.taskOpen; $('taskMode').value = saved.taskMode;
      $('taskMode').dispatchEvent(new Event('change'));
      saved.focus?.focus({preventScroll:true}); window.scrollTo(0,saved.top);
    }
  };
  query.oninput = () => { pending = null; options(); };
  query.onkeydown = event => {
    if (event.isComposing) return;
    if (event.key === 'ArrowDown') { event.preventDefault(); setActive(activeIndex < 0 ? 0 : activeIndex + 1); }
    else if (event.key === 'ArrowUp') { event.preventDefault(); setActive(activeIndex < 0 ? flatButtons.length - 1 : activeIndex - 1); }
    else if (event.key === 'Tab' && !event.shiftKey && flatButtons.length) {
      const currentGroup = flatButtons[Math.max(0, activeIndex)]?.dataset.group;
      const next = flatButtons.findIndex((b, i) => i > activeIndex && b.dataset.group !== currentGroup);
      if (next >= 0) { event.preventDefault(); setActive(next); }
    } else if (event.key === 'Enter') {
      event.preventDefault();
      if (activeIndex >= 0 && !/^([rl]\s*\d+|r\d+\s*[-–—]\s*r?\d+)$/i.test(query.value.trim())) {
        jump(flatRows[activeIndex]);
      } else $('findGo').click();
    }
  };
  $('findGo').onclick = () => {
    const q = query.value.trim(), target = /^([rl])\s*([1-9]\d*)$/i.exec(q);
    const range = /^r([1-9]\d*)\s*[-–—]\s*r?([1-9]\d*)$/i.exec(q);
    if (range && !insights()) {
      stage('timelineTab', () => {
        const [a,b] = range.slice(1).map(Number);
        if (!api().get().requests[a-1] || !api().get().requests[b-1]) { setStatus('选区超出当前记录。'); return; }
        remember(); close(); api().jumpRange(a,b);
      });
      return;
    }
    if (!target) {
      const rows = matches().map(x => x.row), exact = rows.find(row => row[0].toLowerCase() === q.toLowerCase());
      if (exact || rows.length === 1) jump(exact || rows[0]);
      else if (activeIndex >= 0 && flatRows[activeIndex]) jump(flatRows[activeIndex]);
      else setStatus('请输入完整编号，或选择下方功能。');
      return;
    }
    if (insights()) { setStatus('请求号与日志行属于单个会话，请先打开对应会话。'); return; }
    const n = Number(target[2]), request = target[1].toUpperCase() === 'R';
    stage(request ? 'browserTab' : 'timelineTab', () => {
      const report = api().get(), exists = Number.isSafeInteger(n) && (request ? report.requests[n-1] : report.log_rows?.[n-1]);
      if (!exists) { setStatus(q + ' 在当前日志中无可定位记录。'); return; }
      remember(); close();
      if (request) api().jumpRequest(report.requests[n-1]); else api().line(n);
    });
  };

  function isEditable(el) {
    if (!el || el.closest?.('dialog:not([open])')) return false;
    const tag = el.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable;
  }

  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
      e.preventDefault(); $('findOpen').click(); return;
    }
    if (e.altKey && !e.ctrlKey && !e.metaKey && e.key === '[') {
      if (!$('findBack').hidden) { e.preventDefault(); $('findBack').click(); return; }
      if (!$('backToInsights').hidden) { e.preventDefault(); $('backToInsights').click(); return; }
    }
    if (e.key === 'Escape' && isEditable(document.activeElement) && !document.querySelector('dialog[open]')) {
      const el = document.activeElement;
      if (el.type === 'search' && el.value) { el.value = ''; el.dispatchEvent(new Event('input', {bubbles: true})); }
      el.blur();
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || isEditable(document.activeElement)) return;
    if (e.key === '?') { e.preventDefault(); openShortcuts(); return; }
    if (document.querySelector('dialog[open]')) return;
    const k = e.key.toLowerCase();
    if (!insights() && /^[1-5]$/.test(e.key)) {
      const tabs = ['activityTab', 'overviewTab', 'timelineTab', 'browserTab', 'eventsTab'];
      const tab = $(tabs[Number(e.key) - 1]);
      if (tab && !tab.hidden) { e.preventDefault(); api()?.selectTab(tab, tab); }
      return;
    }
    if (e.key === '/') {
      const field = insights() ? $('insightsSearch') :
        !$('activityView').hidden ? $('activitySearch') :
        !$('browserCard').hidden ? $('itemSearch') :
        !$('overviewView').hidden ? $('turnSearch') : null;
      if (field && !field.hidden) { e.preventDefault(); field.focus(); field.select?.(); }
      return;
    }
    if (k === 't') { e.preventDefault(); $('theme')?.click(); return; }
    if (k === 'l') { e.preventDefault(); window.ContextI18n?.toggle(); return; }
    if (k === 'e') { e.preventDefault(); openExportDialog(); return; }
    if (k === 'r') {
      const btn = document.querySelector('#liveSlot button');
      if (btn && !btn.disabled) { e.preventDefault(); btn.click(); }
      return;
    }
    if (!insights() && (k === 'j' || k === 'k')) {
      const delta = k === 'j' ? 1 : -1;
      if (!$('activityView').hidden) {
        const cards = [...$('activityRows').querySelectorAll('.activity-card')];
        if (!cards.length) return;
        const cur = cards.indexOf(document.activeElement?.closest('.activity-card'));
        const next = cards[Math.max(0, Math.min(cards.length - 1, cur < 0 ? 0 : cur + delta))];
        if (next) {
          e.preventDefault();
          if (!next.hasAttribute('tabindex')) next.tabIndex = -1;
          next.focus({preventScroll: false}); next.scrollIntoView({block: 'nearest'});
        }
      } else if (!$('timelineCard').hidden) {
        const bars = [...$('timeline').querySelectorAll('g.bar[data-step]')];
        if (!bars.length) return;
        const cur = bars.indexOf(document.activeElement?.closest('g.bar'));
        const next = bars[Math.max(0, Math.min(bars.length - 1, cur < 0 ? 0 : cur + delta))];
        if (next) { e.preventDefault(); next.focus(); }
      }
    }
  });
})();
