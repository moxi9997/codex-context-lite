/* Compare two independently bounded execution phases using only measurement and outcome records. */
function createPhaseComparison(element, updateChoices, number) {
  const $ = id => document.getElementById(id);
  const sides = [];
  const outcome = row => (row ? ({completed:'成功', failed:'失败', interrupted:'中止'}[row[4]] || '结果未知') +
    (row[5] == null ? '' : ' · 退出码 ' + row[5]) + ' · L' + row[0] : '未选择');
  let scopeKey, dataKey, activeLoad, data, sessions, epoch = 0;
  function input(side, text, node, id) {
    const label = element('label', '', text + ' ');
    node.id = id; label.append(node); side.append(label); return node;
  }
  for (const name of ['A','B']) {
    const field = element('fieldset','phase-side');
    field.append(element('legend','', '阶段 ' + name));
    const side = {};
    for (const [key, title] of [['first','首行 L'],['last','末行 L']]) {
      const node = element('input'); node.type = 'number'; node.min = '1'; node.step = '1';
      side[key] = input(field, title, node, 'phase' + name + key);
      node.addEventListener('input', () => { $('phaseConfirm').checked = false; show(); });
    }
    side.result = input(field, '验收记录', element('select'), 'phase' + name + 'result');
    side.result.onchange = () => { $('phaseConfirm').checked = false; show(); };
    sides.push(side); $('phaseSides').append(field);
  }
  function reset() {
    epoch++; scopeKey = dataKey = activeLoad = data = null;
    $('phaseConfirm').checked = false; $('phaseRows').replaceChildren();
  }
  function measure(points, side) {
    const first = side.first.valueAsNumber, last = side.last.valueAsNumber;
    const valid = points.length && Number.isSafeInteger(first) && Number.isSafeInteger(last) &&
      first >= points[0][0] && first <= last && last <= points.at(-1)[0];
    const rows = valid ? points.filter(row => first <= row[0] && row[0] <= last) : [];
    const commands = rows.filter(r => r[2] === 'command'), requests = rows.filter(r => r[2] === 'request');
    const replies = rows.filter(r => r[2] === 'reply'), timed = replies.filter(r => Number.isFinite(r[3]) && r[4] > 0);
    const known = requests.filter(r => r[3] != null), identified = commands.filter(r => r[6]);
    const lines = new Set(commands.map(r => r[0]));
    const confirmed = identified.filter(r => lines.has(r[7])).length, uncertain = commands.filter(r => lines.has(r[8])).length;
    updateChoices(side.result, [['','选择一条已完成记录'], ...commands.map(r => [String(r[0]), r[3] + ' · ' + outcome(r)])]);
    side.result.disabled = !commands.length;
    const result = commands.find(r => String(r[0]) === side.result.value);
    const begin = rows[0], end = rows.at(-1);
    const elapsed = begin && end ? Date.parse(end[1]) - Date.parse(begin[1]) : NaN;
    const total = (list, k) => list.reduce((a,r) => a + r[k], 0);
    const fraction = (a,b,label) => a + ' / ' + b + ' ' + label;
    return {valid:!!rows.length, result,
      elapsed:{v:Number.isFinite(elapsed) && elapsed >= 0 ? elapsed / 1000 : null, note:begin ? 'L' + begin[0] + '–L' + end[0] : '无时标',
        partial:begin?.[0] !== first || end?.[0] !== last},
      fresh:{v:known.length ? total(known,3) : null, note:fraction(known.length,requests.length,'个请求'), partial:known.length !== requests.length},
      speed:{v:timed.length ? total(timed,3) * 1000 / total(timed,4) : null, note:fraction(timed.length,replies.length,'条回复'), partial:timed.length !== replies.length},
      retries:{v:identified.length ? confirmed : null, note:fraction(identified.length,commands.length,'条命令可识别') + (uncertain ? ' · ' + uncertain + ' 对先后未明' : ''),
        partial:identified.length !== commands.length || uncertain > 0}};
  }
  function show() {
    if (!data) return;
    const metrics = sides.map((s,i) => measure(data[i], s)), [a,b] = metrics;
    const eligible = metrics.every(m => m.valid && m.result?.[4]);
    const confirm = $('phaseConfirm'); confirm.disabled = !eligible;
    if (!eligible) confirm.checked = false;
    const match = eligible && confirm.checked;
    $('phaseStatus').textContent = !metrics.every(m => m.valid) ? '请输入各自范围内的首末日志行。' :
      !eligible ? '在两侧各选择一条结果已记录的阶段内验收记录。' : match ? '已按所选阶段比较，差值为 B − A。' : '请核对目标与验收标准，再显示差值。';
    const host = $('phaseRows'); host.replaceChildren();
    function row(label, cells, delta) {
      const tr = element('tr'); tr.append(element('th','',label));
      for (const cell of cells) {
        const td = element('td','',cell.text);
        if (cell.note) td.append(element('small','',cell.note));
        tr.append(td);
      }
      tr.append(element('td','',delta)); host.append(tr);
    }
    row('验收记录',metrics.map(m => ({text:outcome(m.result), note:m.result?.[3]})),'—');
    for (const [key, label, unit] of [['elapsed','首末记录跨度',' 秒'],['fresh','未缓存输入',' Token'],
      ['speed','正文输出速度',' tok/s'],['retries','阶段内可确认重试',' 次']]) {
      const format = v => number(Number(v.toFixed(2))) + unit;
      const complete = match && metrics.every((m,i) => m[key].v != null && !m[key].partial && !sessions[i].partial);
      const delta = complete ? b[key].v - a[key].v : null;
      row(label,metrics.map(m => ({text:m[key].v == null ? '未记录' : format(m[key].v), note:m[key].note})),
        delta == null ? '—' : (delta > 0 ? '+' : '') + format(delta));
    }
  }
  async function render(a,b,report,load) {
    const enabled = $('taskMode').value === 'phase';
    $('taskWhole').hidden = enabled; $('taskPhases').hidden = !enabled;
    if (!enabled || !a || !b) { reset(); return; }
    const scope = JSON.stringify([a.source_id,b.source_id,report.period,report.days]);
    const changed = scope !== scopeKey;
    if (changed) { reset(); scopeKey = scope; }
    const revision = JSON.stringify([scope, report.revision]);
    sessions = [a,b];
    if (dataKey === revision && data) { show(); return; }
    if (activeLoad === revision) return;
    const ticket = ++epoch;
    activeLoad = revision;
    $('phaseStatus').textContent = '正在读取两段会话的计量和命令结果…';
    $('phaseRows').replaceChildren(); $('phaseConfirm').disabled = true;
    try {
      const pair = await Promise.all([a,b].map(async s => {
        if (Array.isArray(s.phase_points)) return s.phase_points;
        if (!load) throw Error('此报告缺少阶段记录，请重新导出会话汇总。');
        const res = await load(s.source_id);
        if (res.source_id !== s.source_id || res.revision !== report.revision) throw Error('会话已更新，请刷新后重试。');
        return res.points;
      }));
      if (ticket !== epoch) return;
      const old = data;
      data = pair; dataKey = revision;
      for (const [i,points] of data.entries()) {
        const side = sides[i], first = points[0]?.[0], last = points.at(-1)?.[0];
        for (const field of [side.first, side.last]) { field.min = first || 1; field.max = last || 1; }
        if (changed || !side.first.value || !old) {
          side.first.value = first || ''; side.last.value = last || ''; side.result.replaceChildren();
        }
      }
      if (old && $('phaseConfirm').checked) {
        const signature = (points, side) => JSON.stringify(points.filter(r =>
          side.first.valueAsNumber <= r[0] && r[0] <= side.last.valueAsNumber));
        if (sides.some((side,i) => signature(old[i],side) !== signature(data[i],side))) $('phaseConfirm').checked = false;
      }
      show();
    } catch (e) {
      if (ticket !== epoch) return;
      data = null; $('phaseStatus').textContent = e.message;
      for (const side of sides) side.result.replaceChildren();
    } finally { if (ticket === epoch) activeLoad = null; }
  }
  $('phaseConfirm').onchange = show;
  return {render, reset};
}
