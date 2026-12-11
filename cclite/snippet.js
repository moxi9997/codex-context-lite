/* Export only typed readings from the snapshot captured when the dialog opens. */
(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const format = JSON.parse(el('snippetFormat').textContent);
  const dialog = el('snippetDialog');
  const integer = n => Number.isSafeInteger(n) && n >= 0 ? n : null;
  const millis = s => typeof s === 'string' && /(?:Z|[+-]\d\d:\d\d)$/.test(s) && Number.isFinite(Date.parse(s)) ? Date.parse(s) : null;
  const embedded = Boolean(document.documentElement.dataset.entrypoint);
  let selection = null, downloadInHost = null;

  function project({report, target, base, eventLine}, first, last) {
    const requests = report.requests;
    const steps = new Set([target]);
    if (base != null) steps.add(base);
    let origin = null;
    for (let step = first; step <= last; step++) {
      steps.add(step);
      if (origin == null) origin = millis(requests[step - 1].timestamp);
    }
    const models = new Map();
    const rows = Array.from(steps).sort((a,b) => a-b).map(step => {
      const r = requests[step - 1], stamp = millis(r.timestamp);
      if (typeof r.model === 'string' && r.model && !models.has(r.model)) models.set(r.model, models.size + 1);
      const row = {step, line:integer(r.line), snapshot:integer(r.context_line ?? r.line), meter:integer(r.token_count_line ?? r.line),
        ms:origin != null && stamp != null ? stamp - origin : null, model:models.get(r.model) ?? null,
        window:integer(r.window), input:integer(r.input_tokens), compact:r.compaction === true};
      for (const [key,field] of Object.entries(format.usage)) row[key] = integer(r.usage?.[field]);
      return row;
    });
    const events = [];
    for (const e of report.events) {
      const kind = format.kinds.indexOf(e.kind);
      if (steps.has(e.step) && integer(e.line) > 0 && kind >= 0) events.push([e.step, e.line, kind]);
    }
    return {version:1, first, last, target, base, event_line:integer(eventLine), rows, events};
  }

  function bounds() {
    const first = el('snippetFirst').valueAsNumber, last = el('snippetLast').valueAsNumber;
    return integer(first) && integer(last) && first <= last && last <= selection.report.requests.length ? [first,last] : null;
  }
  function preview() {
    const {target, base} = selection;
    const range = bounds();
    el('snippetSource').hidden = true;
    el('snippetSource').value = '';
    el('snippetStatus').textContent = '';
    el('snippetSave').disabled = el('snippetCopy').disabled = !range;
    if (!range) {
      el('snippetScope').textContent = '请输入有效的请求范围（1–' + selection.report.requests.length + '）。';
      return;
    }
    const [first,last] = range;
    const outside = [target,base].filter(s => s != null && (s < first || s > last)).length;
    el('snippetScope').textContent = '打开时定位 R' + target + (base != null ? '，对照 R' + base : '') +
      '。范围 R' + first + '–R' + last + '，共 ' + (last-first+1) + ' 个请求' + (outside ? '，另含 ' + outside + ' 个范围外选点。' : '。');
  }
  function contents() {
    const range = bounds();
    if (!range) return null;
    const data = project(selection, ...range);
    return format.template.replace('__SNIPPET_DATA__', () => JSON.stringify(data));
  }
  function showSource(html) {
    const field = el('snippetSource');
    field.hidden = false; field.value = html; field.focus(); field.select();
    el('snippetStatus').textContent = '已选中完整 HTML。复制后以 UTF-8 保存为 .html 文件即可打开。';
  }
  el('snippetCopy').onclick = async () => {
    const active = selection, html = contents();
    if (html == null) return;
    if (navigator.clipboard?.writeText) {
      try {
        await navigator.clipboard.writeText(html);
        if (active === selection) el('snippetStatus').textContent = '已复制完整 HTML，可粘贴到 UTF-8 的 .html 文件。';
        return;
      } catch (_) { /* Some embedded hosts disable clipboard access. */ }
    }
    if (active === selection) showSource(html);
  };
  el('snippetSave').onclick = async () => {
    const active = selection, html = contents();
    if (html == null) return;
    const name = 'context-snippet-R' + active.target + '.html';
    if (embedded) {
      if (!downloadInHost) { showSource(html); return; }
      el('snippetSave').disabled = true;
      try {
        const result = await downloadInHost(name, html);
        if (active === selection) el('snippetStatus').textContent = result?.isError ? '下载未完成。可重试或复制 HTML。' : '已交给 Codex 保存。';
      } catch (_) {
        if (active === selection) el('snippetStatus').textContent = '宿主未能保存。可重试或复制 HTML。';
      } finally {
        if (active === selection) el('snippetSave').disabled = !bounds();
      }
      return;
    }
    const url = URL.createObjectURL(new Blob([html], {type:'text/html;charset=utf-8'}));
    const a = document.createElement('a');
    a.href = url; a.download = name; document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    el('snippetStatus').textContent = '已发起下载 · ' + name;
  };
  for (const id of ['snippetFirst','snippetLast']) el(id).oninput = preview;
  el('snippetClose').onclick = () => dialog.close();
  dialog.addEventListener('close', () => {
    if (dialog.open) return;
    selection = null;
    el('snippetSource').value = '';
  });
  window.ContextSnippet = {
    setDownload(handler) { downloadInHost = handler; },
    close() { if (dialog.open) dialog.close(); },
    open(context, first, last) {
      selection = context;
      for (const [id, value] of [['snippetFirst',first],['snippetLast',last]]) {
        el(id).max = context.report.requests.length; el(id).value = value;
      }
      el('snippetSave').hidden = embedded && !downloadInHost;
      preview(); dialog.showModal();
    }
  };
})();
