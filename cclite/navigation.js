(() => {
  'use strict';
  const $ = id => document.getElementById(id), dialog = $('findDialog'), query = $('findQuery');
  const insights = () => document.body.dataset.insights === 'true';
  const api = window.ContextReport;
  const sections = [
    ['失败与重试','activityTab','activityFilters'], ['目标窗口','timelineTab','capacity'],
    ['四轨耗时','timelineTab','phaseTrace'], ['缓存命中变化','timelineTab','cacheIncidents'],
    ['摘要试算','timelineTab','trimOutput'], ['选区分析','timelineTab','rangeAnalysis'],
    ['概览','overviewTab'], ['时间线','timelineTab'], ['浏览器','browserTab'], ['事件','eventsTab']
  ];
  const globalSections = [['阶段 A/B 对照',null,'taskCompare'], ['会话排行',null,'insightsSessionCard'],
    ['两周对比',null,'insightsPeriods'], ['活动热力图',null,'insightsTrends']];
  let origin, previous, pending, staged = false, completed = false;
  const close = () => { if (dialog.open) dialog.close(); };
  const setStatus = text => { $('findStatus').textContent = text; };
  $('findKey').textContent = /Mac|iPad|iPhone/.test(navigator.platform) ? '⌘ K' : 'Ctrl K';
  function matches() {
    const q = query.value.trim().toLowerCase();
    return (insights() ? globalSections : sections).filter(([name]) => name.toLowerCase().includes(q));
  }
  function options() {
    $('findOptions').replaceChildren();
    for (const row of matches()) {
      const button = document.createElement('button');
      button.type = 'button'; button.textContent = row[0]; button.onclick = () => jump(row);
      $('findOptions').append(button);
    }
    setStatus('');
  }
  function open() {
    if (document.querySelector('dialog[open]') && !dialog.open) return;
    if (!dialog.open) {
      origin = insights() ? {top:window.scrollY, focus:document.activeElement,
        taskMode:$('taskMode').value, taskOpen:$('taskCompare').open} : api.navigationState();
      query.placeholder = insights() ? '阶段 A/B 对照、活动热力图' : 'R1732、L12914、R1720–R1734';
      origin.unbound = api?.get().path === 'unbound' || api?.hasBinding?.() === false;
      staged = completed = false; query.value = ''; options(); dialog.showModal();
    }
    query.focus(); query.select();
  }
  function remember() { completed = true; previous = origin; $('findBack').hidden = !previous; }
  function focusSection(id) {
    const node = $(id);
    if (!node || node.hidden) return false;
    if (node.tagName === 'DETAILS') node.open = true;
    if (id === 'capacity') api.prepareCapacity();
    const focus = node.querySelector('summary,button,input,select') || node;
    if (!focus.matches('summary,button,input,select,[tabindex]')) focus.tabIndex = -1;
    focus.focus({preventScroll:true}); node.scrollIntoView({block:'nearest'}); return true;
  }
  function visibleSection(row) {
    if (row[1]) api.selectTab($(row[1]));
    if (row[0] === '失败与重试') {
      $('activityFailuresCard').click(); document.querySelector('#activityFilters [data-filter="failure"]').focus();
    } else if (row[2]) {
      focusSection(row[2]);
      if (row[2] === 'taskCompare') { $('taskMode').value = 'phase'; $('taskMode').dispatchEvent(new Event('change')); }
    }
    else if (row[1]) $(row[1]).focus();
  }
  function jump(row) {
    if (insights() && $(row[2]).hidden) { setStatus('当前范围没有该视图的数据。'); return; }
    if (row[1] && row[1] !== 'activityTab') {
      stage(row[1], () => { remember(); close(); visibleSection(row); });
    } else { remember(); close(); visibleSection(row); }
  }
  function stage(tab, action) {
    if (document.body.dataset.panelState === 'unbound') { setStatus('当前面板未绑定会话。'); return; }
    const ready = () => {
      const r = api.get();
      return (!api.hasBinding || api.hasBinding()) && r.path !== 'unbound' && r.view !== 'activity' && (tab !== 'browserTab' || r.view !== 'history');
    };
    if (ready()) { action(); return; }
    staged = true; pending = {ready, action}; setStatus('正在读取当前会话的历史…');
    api.selectTab($(tab));
  }
  document.addEventListener('context-loaded', () => {
    if (pending && pending.ready()) { const {action} = pending; pending = null; action(); }
  });
  document.addEventListener('context-load-error', event => {
    if (!pending) return;
    pending = null; setStatus(event.detail || '读取失败，请重试。');
  });
  document.addEventListener('context-source-change', () => {
    if (pending && origin?.unbound && api?.get().path !== 'unbound') { origin.unbound = false; return; }
    pending = origin = previous = null; $('findBack').hidden = true; close();
  });
  $('findOpen').onclick = open;
  $('findClose').onclick = close;
  dialog.addEventListener('close', () => {
    if (staged && origin && !completed) api?.restoreNavigation(origin);
    pending = null;
  });
  $('findBack').onclick = () => {
    const saved = previous; previous = null; $('findBack').hidden = true;
    if (!saved) return;
    if (saved.tab) api.restoreNavigation(saved);
    else {
      $('taskCompare').open = saved.taskOpen; $('taskMode').value = saved.taskMode;
      $('taskMode').dispatchEvent(new Event('change'));
      saved.focus?.focus({preventScroll:true}); window.scrollTo(0,saved.top);
    }
  };
  query.oninput = () => { pending = null; options(); };
  query.onkeydown = event => {
    if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); $('findGo').click(); }
  };
  $('findGo').onclick = () => {
    const q = query.value.trim(), target = /^([rl])\s*([1-9]\d*)$/i.exec(q);
    const range = /^r([1-9]\d*)\s*[-–—]\s*r?([1-9]\d*)$/i.exec(q);
    if (range && !insights()) {
      stage('timelineTab', () => {
        const [a,b] = range.slice(1).map(Number);
        if (!api.get().requests[a-1] || !api.get().requests[b-1]) { setStatus('选区超出当前记录。'); return; }
        remember(); close(); api.jumpRange(a,b);
      });
      return;
    }
    if (!target) {
      const rows = matches(), exact = rows.find(row => row[0].toLowerCase() === q.toLowerCase());
      if (exact || rows.length === 1) jump(exact || rows[0]); else setStatus('请输入完整编号，或选择下方功能。');
      return;
    }
    if (insights()) { setStatus('请求号与日志行属于单个会话，请先打开对应会话。'); return; }
    const n = Number(target[2]), request = target[1].toUpperCase() === 'R';
    stage(request ? 'browserTab' : 'timelineTab', () => {
      const report = api.get(), exists = Number.isSafeInteger(n) && (request ? report.requests[n-1] : report.log_rows?.[n-1]);
      if (!exists) { setStatus(q + ' 在当前日志中无可定位记录。'); return; }
      remember(); close();
      if (request) api.jumpRequest(report.requests[n-1]); else api.line(n);
    });
  };
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
      e.preventDefault(); $('findOpen').click();
    }
  });
})();
