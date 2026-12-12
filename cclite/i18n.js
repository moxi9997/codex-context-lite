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
    coldStartTitle: 'Cold-Start Tax & MCP',
    reasoningTitle: 'Reasoning Ratio & Effort',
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
    '最新活动': 'Latest Activity',
    '最近活动': 'Last Activity',
    '静默时长': 'Idle Time',
    '窗口占用': 'Window Usage',
    '输出速度': 'Output Speed',
    '本轮失败': 'Turn Fails',
    '参考消费（估算）': 'Ref Cost (est.)',
    '缓存命中省钱': 'Cache Savings',
    '8h 工作日预测': '8h Workday Est.',
    '工具': 'Tool',
    '调用': 'Calls',
    '输出': 'Outputs',
    '计时': 'Timed',
    '均值 / 秒': 'Avg / s',
    '总计 / 秒': 'Total / s',
    '轮次': 'Turn',
    '状态': 'Status',
    '全部': 'All',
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
    '来源 / MCP Server': 'Source / MCP Server',
    'Schema 工具数': 'Schema Tools',
    '实测调用': 'Measured Calls',
    '输出 Token': 'Output Tokens',
    '推理 Token': 'Reasoning Tokens',
    '推理占比': 'Reasoning Ratio',
    '推理耗时': 'Reasoning Time',
    '省钱与提速建议': 'Optimization Playbook',
    '定制 /compact 建议': 'Tailored /compact Prompt',
    '涉及会话': 'Sessions',
    '调用次数': 'Calls',
    'Schema 估算': 'Schema Est.',
    '平均单次': 'Avg / Call',
    '读取次数': 'Reads',
    '跨会话 MCP Server 开销排行': 'Cross-Session MCP Server Cost Ranking',
    'Skill 注入与读取记录': 'Skill Injections & Reads',
  };

  let lang = 'zh', applying = false, queued = false;
  function remember(node) {
    if (!Object.prototype.hasOwnProperty.call(node.dataset, 'zhText')) {
      node.dataset.zhText = node.textContent;
    }
  }
  function apply(next) {
    lang = next === 'en' ? 'en' : 'zh';
    applying = true;
    try {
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
      const selectors = 'h1,h2,h3,th,summary,summary > strong,.compact-rx strong,button[data-filter],button[data-mode],.activity-stat span,.economy-cell span,#showSlowTurns,#liveRefresh,#livePause';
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
    } finally {
      applying = false;
    }
  }
  function toggle() {
    const next = lang === 'zh' ? 'en' : 'zh';
    try { localStorage.setItem(STORAGE, next); } catch {}
    apply(next);
  }
  document.getElementById('langToggle')?.addEventListener('click', toggle);
  if (typeof MutationObserver === 'function') {
    const observer = new MutationObserver(() => {
      if (applying || lang !== 'en' || queued) return;
      queued = true;
      Promise.resolve().then(() => { queued = false; if (lang === 'en') apply('en'); });
    });
    observer.observe(document.body, {childList: true, subtree: true});
  }
  try {
    const saved = localStorage.getItem(STORAGE);
    if (saved === 'en') apply('en');
  } catch {}
  window.ContextI18n = {get: () => lang, apply, toggle};
})();
