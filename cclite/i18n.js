(() => {
  'use strict';
  const STORAGE = 'cclite_lang_v1';
  const EN_BY_ID = {
    activityTab: 'Live Tail',
    overviewTab: 'Overview',
    timelineTab: 'Timeline',
    browserTab: 'Browser',
    eventsTab: 'Events',
    exportMd: 'Redacted MD',
    theme: 'Theme',
    findTitle: 'Find / Jump',
    findGo: 'Jump',
    findClose: 'Close',
    shortcutsTitle: 'Keyboard Shortcuts',
    shortcutsClose: 'Close',
    redactedExportTitle: 'Export Redacted Markdown Review',
    redactedExportCopy: 'Copy Markdown',
    redactedExportSave: 'Download .md',
    redactedExportClose: 'Close',
    healthTitle: 'Session Health',
    healthCopyCompact: 'Copy /compact',
    fleetTitle: 'Subagent Fleet',
    residencyTitle: 'Tool Output Residency',
    browseToolHistory: 'Browse by Program / File',
    fileInspectorTitle: 'File Activity Inspector',
    slowHeading: 'Slow Turns & Step Waterfall',
    browserTitle: 'Context Browser',
    chooseSource: 'Open Rollout File',
    timelineSnippet: 'Export Snippet',
    browserSnippet: 'Export Snippet',
    compareRequests: 'Compare',
    insightsStarFilter: '★ Starred',
    taskCopyMd: 'Copy A/B MD',
    noteDialogTitle: 'Session Star, Tags & Note',
    noteSaveBtn: 'Save',
    noteCloseBtn: 'Close',
  };
  const EN_EXACT = {
    '上下文统计': 'Context Stats',
    'Token 统计': 'Token Usage',
    '时间统计': 'Timing Stats',
    '当前上下文': 'Current Context',
    '诊断线索': 'Diagnostic Findings',
    '工具分布': 'Tool Distribution',
    '轮次回放': 'Turn Replay',
    '上下文时间线': 'Context Timeline',
    '上下文事件': 'Context Events',
    '7 天用量': '7-Day Usage',
    '活动热力图': 'Activity Heatmap',
    '两周对比': 'Two-Week Comparison',
    '同任务 A/B 对照': 'Task A/B Comparison',
    '参考费用与燃尽率': 'Reference Cost & Burn Rate',
    'Token 构成': 'Token Breakdown',
    '官方计量': 'Official Totals',
    '项目排行': 'Projects',
    '工具排行': 'Tools',
    '模型用量': 'Models',
    '日志搜索': 'Log Search',
    '会话汇总': 'Insights',
    '选区分析': 'Range Analysis',
    '四轨耗时': 'Four-Lane Wall Time',
    '目标窗口容量试算': 'Target Window Replay',
    '单份工具输出摘要试算': 'Output Trim Simulation',
    '缓存命中变化': 'Cache Hit Incidents',
    '请求缓存诊断': 'Request Cache Diagnostics',
    '命令与文件历史': 'Command & File History',
    '正在等什么': 'Pending Tools',
    '全部': 'All',
    '工具': 'Tools',
    '失败': 'Failures',
    '模型': 'Model',
    '用户': 'User',
    '系统': 'System',
    '较新': 'Newer',
    '更早': 'Older',
    '上一页': 'Prev',
    '下一页': 'Next',
    '刷新': 'Refresh',
    '暂停更新': 'Pause',
    '恢复更新': 'Resume',
    '查看慢轮次': 'Slow Turns & Waterfall',
    '数据口径、来源与诊断': 'Methodology, Sources & Diagnostics',
  };

  let lang = 'zh';
  function remember(node) {
    if (!Object.prototype.hasOwnProperty.call(node.dataset, 'zhText')) {
      node.dataset.zhText = node.textContent;
    }
  }
  function apply(next) {
    lang = next === 'en' ? 'en' : 'zh';
    document.documentElement.dataset.lang = lang;
    document.documentElement.lang = lang === 'en' ? 'en' : 'zh-CN';
    const toggle = document.getElementById('langToggle');
    if (toggle) {
      toggle.textContent = lang === 'en' ? '中文' : 'EN';
      toggle.setAttribute('aria-label', lang === 'en' ? '切换为简体中文 (l)' : 'Switch to English (l)');
    }
    for (const [id, enText] of Object.entries(EN_BY_ID)) {
      const node = document.getElementById(id);
      if (!node) continue;
      remember(node);
      node.textContent = lang === 'en' ? enText : node.dataset.zhText;
    }
    const selectors = 'h1,h2,h3,summary,summary > strong,button[data-filter],button[data-mode],#showSlowTurns,#liveRefresh,#livePause';
    for (const node of document.querySelectorAll(selectors)) {
      if (node.id && EN_BY_ID[node.id]) continue;
      if (node.children.length > 0 && !node.matches('button[data-mode]')) continue;
      if (node.matches('button[data-mode]')) {
        const first = node.firstChild;
        if (first && first.nodeType === 3) {
          const raw = node.dataset.zhText ?? first.textContent.trim();
          if (!node.dataset.zhText) node.dataset.zhText = raw;
          if (EN_EXACT[raw]) first.textContent = (lang === 'en' ? EN_EXACT[raw] : raw) + (node.children.length ? ' ' : '');
        }
        continue;
      }
      const raw = node.dataset.zhText ?? node.textContent.trim();
      if (EN_EXACT[raw]) {
        remember(node);
        node.textContent = lang === 'en' ? EN_EXACT[raw] : node.dataset.zhText;
      }
    }
  }
  function toggle() {
    const next = lang === 'zh' ? 'en' : 'zh';
    try { localStorage.setItem(STORAGE, next); } catch {}
    apply(next);
  }
  document.getElementById('langToggle')?.addEventListener('click', toggle);
  try {
    const saved = localStorage.getItem(STORAGE);
    if (saved === 'en') apply('en');
  } catch {}
  window.ContextI18n = {get: () => lang, apply, toggle};
})();
