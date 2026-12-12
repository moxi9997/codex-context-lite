#!/usr/bin/env python3
"""Offline MCP Apps host simulation in installed Chromium; not a Codex UI test."""
import argparse
import html
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cclite.mcp import Server, panel_html
from cclite.report import render_html
from tests.build_fixtures import META, context, event, message, record, tc, timed_reply, u
from tests.test_activity import completed
from tests.test_live import encoded

HARNESS = r'''<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;height:100%;font:12px system-ui}header{padding:5px 12px;background:#eee}iframe{width:100%;height:calc(100% - 27px);border:0;color-scheme:dark}#panel-check-results{display:none}
</style></head><body><header>离线 MCP Apps 协议测试宿主 · 非 Codex 客户端截图</header>
<iframe id="panel" title="Context" sandbox="allow-scripts allow-same-origin"></iframe><script>
const fixture=__DATA__,frame=document.querySelector('iframe');
const sidebar=fixture.entrypoint==='global';
const offline=fixture.entrypoint==='offline';
const mediaTheme=window.innerWidth<500;
let snapshots=0, phase=0, calls=[], lastActivityArgs, rejectNext=false, unavailable=false, checks=[];
let download=null;
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const check=(name,value)=>{checks.push({name,ok:!!value});if(!value)throw Error(name);};
async function until(fn){for(let i=0;i<400;i++){if(fn())return;await wait(10);}throw Error('wait timed out');}
window.addEventListener('message',event=>{
 if(event.source!==frame.contentWindow)return;
 const m=event.data;if(m.jsonrpc!=='2.0'||!m.id)return;
 let result;
 if(m.method==='ui/initialize'){result={protocolVersion:'2026-01-26',hostInfo:{name:'fixture-host',version:'1'},hostCapabilities:mediaTheme?{serverTools:{}}:{serverTools:{},downloadFile:{}},hostContext:mediaTheme?{}:{theme:'dark'}};}
 else if(m.method==='ui/download-file'){download=m.params.contents;result={};}
 else if(m.method==='tools/call'){
  const {name,arguments:args}=m.params;calls.push(name);
  if(name==='context_snapshot'){
   snapshots++;
   if(rejectNext){rejectNext=false;frame.contentWindow.postMessage({jsonrpc:'2.0',id:m.id,error:{code:-32603,message:'synthetic failure'}},'*');return;}
   const group=args.source_id===fixture.historySource?fixture.historyViews:fixture.views[phase];
   result=unavailable&&args.source_id!==fixture.historySource?fixture.unbound:
     group[args.view+'@'+(args.since||'')]||group[args.view+'@'];
  }else if(name==='context_sessions')result=fixture.sessions;
  else if(name==='context_insights'){
   result=args.meter_date?fixture.dayInsights:args.meter_days?fixture.recentInsights:fixture.insights;
   if(args.phase_source)result=fixture.phaseData[args.phase_source];
   if(args.since===result._meta.contextLite.revision)result={_meta:{contextLite:{kind:'unchanged',revision:args.since}}};
  }
  else if(name==='context_item')result=args.index===fixture.removedIndex?fixture.removedItem:fixture.item;
  else if(name==='context_search')result=fixture.searchHit;
  else if(name==='context_activity'){
    lastActivityArgs=args;
    const key=args.retry_line?'retry:'+args.retry_line:args.retry_state?'retry-state:'+args.retry_state:
      args.group?args.group+':'+(args.subject||''):args.failed_after!=null?'new-failure':args.kind+':'+(args.query||'');
    result=args.turn_id?fixture.replay:(args.source_id===fixture.historySource?fixture.historyActivity:fixture.activity[phase])[key];
  }
 }else{frame.contentWindow.postMessage({jsonrpc:'2.0',id:m.id,error:{code:-32601,message:'unsupported'}},'*');return;}
 frame.contentWindow.postMessage({jsonrpc:'2.0',id:m.id,result},'*');
});
frame.srcdoc=fixture.html;
(async()=>{
 await until(()=>offline ? frame.contentDocument?.querySelector('#insightsSessions .insights-session') :
   frame.contentDocument?.querySelector('#liveSessionSelect:not(:disabled)')&&
   frame.contentDocument.querySelector(sidebar?'#insightsKpis .card':'#activityRows .activity-card'));
 // Enter the embedded panel before exercising keyboard focus and synthetic clicks.
 frame.focus();
 const doc=frame.contentDocument, q=id=>doc.getElementById(id), state=()=>frame.contentWindow.ContextReport.get();
 const visiblePanels=()=>[...doc.querySelectorAll('[role="tabpanel"]')].filter(panel=>panel.getClientRects().length);
 function activeTab(id){
   const visible=visiblePanels();
   return visible.length===1&&visible[0].id===q(id).getAttribute('aria-controls')&&q(id).getAttribute('aria-selected')==='true';
 }
 const picker=q('liveSessionSelect');
 if(!offline)check('refresh shows the version loaded by this panel',q('liveRefresh').nextElementSibling===q('panelVersion')&&
   q('panelVersion').textContent==='v'+doc.documentElement.dataset.version&&q('panelVersion').getBoundingClientRect().width>0);
 const kpi=index=>q('insightsKpis').children[index]?.querySelector('.big').textContent;
 function choose(value){picker.value=value;picker.dispatchEvent(new frame.contentWindow.Event('change'));}
 function hostContext(params){frame.contentWindow.postMessage({jsonrpc:'2.0',method:'ui/notifications/host-context-changed',params},'*');}
 async function overviewDrilldowns(){
   const list=q('insightsSessions'),project=q('insightsProject'),metric=q('insightsMetric');
   const mode=name=>q('insightsListModes').querySelector('[data-mode="'+name+'"]').click();
   const select=(control,value)=>{control.value=value;control.dispatchEvent(new frame.contentWindow.Event('change'));};
   q('taskCompare').open=true;
   await until(()=>q('taskA').options.length>2);
   select(q('taskA'),fixture.historySource);
   select(q('taskB'),[...q('taskB').options].find(o=>o.value&&o.text.includes('当前项目检查')).value);
   check('manual comparison uses two distinct sessions and shows evidence coverage',
     !q('taskReadings').hidden&&!Array.from(q('taskB').options).some(o=>o.value===fixture.historySource)&&
     q('taskRows').textContent.includes('未缓存输入')&&q('taskRows').textContent.includes('条测速回复')&&q('taskRows').textContent.includes('未记录'));
   select(q('taskMode'),'phase');
   await until(()=>q('phaseRows').children.length===5);
   check('phase points are available in the active scope', q('phaseAfirst').value!==''&&q('phaseBfirst').value!=='');
   check('phase details use on-demand native reads or embedded offline data',offline?calls.length===0:calls.filter(x=>x==='context_insights').length>=3);
   select(q('taskMode'),'whole');
   q('taskCompare').open=false;
   mode('tools');q('insightsPrograms').open=true;
   await until(()=>q('programRows').querySelector('[data-program="fixture-command"]'));
   const program=q('programRows').querySelector('[data-program="fixture-command"]');
   program.open=true;
   check('program ranking counts command records including failed ones',program.querySelector('summary').textContent.includes('2 次')&&
     program.textContent.includes('2 条失败记录')&&program.textContent.includes('当前项目检查'));
   if(!offline){
     program.querySelector('button').click();
     await until(()=>q('insightsView').hidden&&!q('subjectBar').hidden&&q('activityRows').querySelector('.activity-card'));
     check('program ranking opens its scoped session history',q('subjectLabel').textContent.includes('fixture-command')&&lastActivityArgs.subject==='fixture-command');
     q('backToInsights').click();await until(()=>!q('insightsView').hidden&&q('programRows').contains(doc.activeElement));
   }
   mode('sessions');
   q('insightsPeriods').open=true;
   const periodRows=q('periodMetrics').rows;
   check('two weeks show separate metered request volume, intensity and weighted reply speed',
     !q('insightsPeriods').hidden&&periodRows[0].cells[2].textContent==='3'&&
     periodRows[1].cells[2].textContent==='100 Token'&&periodRows[2].cells[2].textContent==='58 tok/s'&&
     periodRows[1].cells[1].textContent==='—'&&q('periodCoverage').textContent.includes('3/3 个请求含缓存计量'));
   mode('models');
   const model=list.querySelector('.insights-model'),values=row=>[...row.querySelectorAll('.insights-model-value')]
     .map(cell=>[...cell.childNodes].find(n=>n.nodeType===3)?.textContent);
   check('model usage counts deduplicated ordinary requests across chats',model&&
     values(model.querySelector('summary')).slice(0,4).join(',')==='3,300,60,80%');
   check('global model speed weights the visible tokens of all three replies by their durations',
     values(model.querySelector('summary'))[4]==='58.0 tok/s'&&model.querySelector('summary').textContent.includes('3 条回复'));
   model.querySelector('summary').click();
   await until(()=>model.querySelector('.model-session'));
   check('model breakdown includes the individual chats',model.querySelectorAll('.model-session').length===2&&
     [...model.querySelectorAll('.model-session')].some(r=>r.textContent.includes('中文历史会话')&&values(r)[1]==='40'));
   check('model breakdown fits the viewport',doc.documentElement.scrollWidth<=frame.clientWidth);
   mode('projects');
   const group=[...list.querySelectorAll('button')].find(row=>row.textContent.includes('/archive/项目'));
   check('same project basename keeps distinct selectable paths',group&&
     [...project.options].some(option=>option.text==='/archive/项目')&&[...project.options].some(option=>option.text.includes('测试 用户')));
   group.click();
   check('period comparison also follows the selected project',periodRows[0].cells[2].textContent==='1'&&
     periodRows[1].cells[2].textContent==='40 Token'&&periodRows[2].cells[2].textContent==='20 tok/s'&&
     q('periodChanges').textContent.includes('中文历史会话')&&doc.documentElement.scrollWidth<=frame.clientWidth);
   check('project rank scopes the whole report',kpi(0)==='1'&&kpi(1)==='100'&&list.textContent.includes('中文历史会话'));
   mode('models');
   check('model usage follows project scope',values(list.querySelector('summary')).join(',')==='1,40,20,80%,20.0 tok/s');
   mode('sessions');
   const largest=q('largestSource');
   check('largest chat uses the selected project as denominator',largest.textContent.includes('100.0%')&&largest.title.includes('中文历史会话'));
   largest.click();
   if(offline){
     check('offline largest source locates the matching session row',list.contains(doc.activeElement)&&doc.activeElement.dataset.source===fixture.historySource);
   }else{
     await until(()=>state().meta.id==='history-thread'&&doc.body.dataset.panelState==='ready');
     q('backToInsights').click();
     await until(()=>!q('insightsView').hidden&&doc.activeElement===q('largestSource'));
     check('return from largest chat restores its control and project',kpi(0)==='1'&&project.value!=='');
   }
   select(metric,'uncached_input_tokens');
   const day='[data-day="'+fixture.historyDay+'"]';
   check('project queries share the daily trend and heatmap metric',
     q('insightsHeat').querySelector(day).title.includes('未缓存输入 · 40 Token')&&q('insightsBars').querySelector(day).title.includes('40 Token'));
   if(!offline){
     const heat=q('insightsHeat'),stops=heat.querySelectorAll('button[tabindex="0"]');
     check('each date chart has one keyboard stop',stops.length===1&&q('insightsBars').querySelectorAll('button[tabindex="0"]').length===1);
     stops[0].focus();
     const last=Date.parse(stops[0].dataset.day);
     stops[0].dispatchEvent(new frame.contentWindow.KeyboardEvent('keydown',{key:'ArrowLeft',bubbles:true}));
     check('calendar arrow moves one week without changing the reporting date',last-Date.parse(doc.activeElement.dataset.day)===7*86400000&&
       heat.contains(doc.activeElement)&&kpi(1)==='100');
     const row=list.firstElementChild;
     row.focus();
     const previousCalls=calls.filter(name=>name==='context_insights').length;
     q('liveRefresh').click();
     await until(()=>calls.filter(name=>name==='context_insights').length>previousCalls);await wait(30);
     check('unchanged overview keeps the focused row and selected scope',row===list.firstElementChild&&doc.activeElement===row&&kpi(0)==='1');
   }
   [...q('insightsComposition').querySelectorAll('button')].find(part=>part.textContent.startsWith('输出')).click();
   check('composition opens the selected metric',metric.value==='output_tokens'&&
     q('insightsHeat').querySelector(day).title.includes('20 Token')&&doc.activeElement===metric);
   select(project,'');mode('tools');
   [...list.querySelectorAll('button')].find(tool=>tool.dataset.rankKey==='read_fixture').click();
   select(q('insightsSort'),'calls');
   check('tool drilldown shows whole matching chats and preserves global totals',list.querySelectorAll('.insights-session').length===1&&
     list.textContent.includes('中文历史会话')&&list.querySelector('.insights-session-counts').textContent==='1 次调用'&&
     q('insightsMatchTotal').textContent==='1 次调用 · 匹配会话处理量 100 Token'&&kpi(1)==='480');
   q('insightsClearTool').click();select(metric,'tokens');
   check('clear tool filter restores all chats',list.querySelectorAll('.insights-session').length===3&&q('insightsSort').value==='activity');
   const sort=q('insightsSort'),search=q('insightsSearch');
   select(sort,'occupancy');
   const first=list.firstElementChild;
   check('window ranking uses a request ratio and places unknown windows last',
     first.dataset.source===fixture.historySource&&first.querySelector('.insights-occupancy').textContent.includes('80%')&&
     list.lastElementChild.querySelector('.insights-occupancy').textContent.includes('—'));
   const peakTitle=first.querySelector('.insights-occupancy [title]').title;
   check('peak exposes the exact input, window, model and request',peakTitle.includes('80 / 100')&&
     peakTitle.includes('test-model')&&peakTitle.includes('R1'));
   if(offline){
     check('offline aggregate exposes the last compression line',first.textContent.includes('最近压缩 · L9'));
     list.querySelector('[data-action="occupancy"]').click();
     check('offline peak opens the exact metering record',list.querySelector('.insights-reading').textContent.includes('R1 · test-model · 输入 80 / 窗口 100 · L6'));
     list.querySelector('[data-action="compaction"]').click();
     const slim=list.querySelector('.insights-reading');
     check('offline compression opens the two available meter endpoints',slim.textContent.includes('最近压缩 · L9')&&
       slim.textContent.includes('输入 80 / 窗口 100')&&slim.textContent.includes('等待下一次计量')&&calls.length===0);
     list.querySelector('[data-action="compaction"]').click();
   }else{
     select(project,JSON.stringify('/archive/项目'));
     search.value='中文';search.dispatchEvent(new frame.contentWindow.Event('input'));
     q('insightsHeat').querySelector(day).click();
     await until(()=>q('insightsScope').textContent.includes(fixture.historyDay)&&doc.body.dataset.panelState==='ready');
     const activate=action=>list.querySelector('[data-action="'+action+'"]').click();
     async function back(action){
       q('backToInsights').click();
       await until(()=>!q('insightsView').hidden&&doc.activeElement?.dataset.action===action&&doc.body.dataset.panelState==='ready');
     }
     q('periodChanges').querySelector('button').click();
     await until(()=>activeTab('activityTab')&&state().meta.id==='history-thread');
     await back('period');
     check('period contributor opens the chat and returns to its focused row',
       q('insightsPeriods').open&&q('periodChanges').contains(doc.activeElement)&&q('periodRange').textContent.includes(fixture.historyDay));
     activate('occupancy');
     await until(()=>q('insightsView').hidden&&activeTab('browserTab')&&doc.activeElement===q('browserTitle'));
     check('peak from Insights opens the verified historical request across a continuation',
       state().source_snapshot.parts===2&&q('browserPosition').textContent==='R1 · L5'&&
       q('browserReading').textContent==='test-model · 80 / 100 · 80%'&&q('locateNotice').hidden);
     await back('occupancy');
     check('return from peak restores date, project, search, sorting and focus',sort.value==='occupancy'&&
       project.value===JSON.stringify('/archive/项目')&&search.value==='中文'&&q('insightsScope').textContent.includes(fixture.historyDay)&&
       doc.activeElement.dataset.source===fixture.historySource);
     activate('compaction');
     await until(()=>q('insightsView').hidden&&!q('compactionDetail').hidden&&q('browserPosition').textContent.startsWith('L7 ·'));
     check('filtered recent compression opens the event in the prefix',activeTab('browserTab')&&q('compactBefore').textContent==='80');
     await back('compaction');
     q('insightsDayReset').click();
     await until(()=>q('insightsDayReset').hidden&&doc.body.dataset.panelState==='ready');
     activate('compaction');
     await until(()=>q('insightsView').hidden&&!q('compactionDetail').hidden&&q('browserPosition').textContent.startsWith('L9 ·'));
     check('whole-chat recent compression opens the later segment',q('compactGroup').selectedOptions[0].textContent.includes('L9'));
     await back('compaction');
     mode('activity');
     search.value='fixture-lookup';search.dispatchEvent(new frame.contentWindow.Event('input'));
     await until(()=>q('lookupHits').querySelector('button'));
     const hit=q('lookupHits').firstElementChild;
     check('global search displays the matched command, chat and logical line',hit.dataset.source===fixture.historySource&&
       hit.textContent.includes('#4')&&hit.textContent.includes('fixture-lookup'));
     hit.click();
     await until(()=>activeTab('activityTab')&&doc.activeElement?.dataset.line==='4');
     check('search drilldown opens a verified prefix line, independent of recent activity',state().source_snapshot.parts===2&&q('activitySearch').value==='#4');
     await back('activity-4');
     check('return from log search restores query and hit',search.value==='fixture-lookup'&&doc.activeElement.dataset.action==='activity-4');
     mode('sessions');
     select(project,'');
   }
   select(sort,'activity');
 }
 if(offline){
   await overviewDrilldowns();
   check('offline Insights keeps all single-chat panels out of view',visiblePanels().length===0);
   check('offline export uses only embedded data',calls.length===0&&!q('insightsBars').querySelector('button')&&q('insightsControls').hidden);
   check('offline overview fits its viewport',doc.documentElement.scrollWidth<=frame.contentWindow.innerWidth);
   const pair=fixture.taskFixture;
   frame.contentWindow.ContextInsights.render(pair);
   q('taskCompare').open=true;
   await until(()=>q('taskA').options.length===3);
   for(const [id,exit] of [['taskA',1],['taskB',0]]){
     const session=pair.sessions.find(s=>Object.values(s.task.tests)[0]?.exit_code===exit);
     q(id).value=session.source_id;q(id).dispatchEvent(new frame.contentWindow.Event('change'));
   }
   const cells=q('taskRows').firstElementChild.cells;
   check('shared test evidence compares the same invocation across sessions',q('taskTest').length===3&&
     cells[1].textContent.includes('失败')&&cells[1].textContent.includes('退出码 1')&&
     cells[2].textContent.includes('通过')&&cells[2].textContent.includes('退出码 0')&&calls.length===0);
   const change=(id,value)=>{q(id).value=value;q(id).dispatchEvent(new frame.contentWindow.Event('change'));};
   change('taskMode','phase');await until(()=>q('phaseRows').children.length===5);
   change('phaseAresult','4');change('phaseBresult','4');
   check('independent acceptance can use two different test runners',q('phaseRows').textContent.includes('pytest')&&q('phaseRows').textContent.includes('cargo test')&&!q('phaseConfirm').disabled);
   check('manual phase deltas require explicit confirmation',q('phaseRows').children[1].lastChild.textContent==='—');
   q('phaseConfirm').click();
   check('confirmed equal wall times and retry counts stay true zeros',q('phaseRows').children[1].lastChild.textContent==='0 秒'&&q('phaseRows').lastChild.lastChild.textContent==='0 次');
   q('phaseAfirst').value=4;q('phaseAfirst').dispatchEvent(new frame.contentWindow.Event('input'));
   check('changing one phase clears comparability and leaves the other range intact',!q('phaseConfirm').checked&&q('phaseBfirst').value==='2');
   q('taskCompare').open=false;
   frame.contentWindow.ContextInsights.render(JSON.parse(q('reportData').textContent));
   return;
 }
 if(sidebar){
   const overview=picker.options[0];
   check('sidebar launches directly into Insights',!q('insightsView').hidden&&overview.selected&&overview.text==='所有会话 · Insights');
   check('sidebar Insights hides the single-chat tab bar and panels',visiblePanels().length===0&&!q('overviewTab').getClientRects().length);
   check('sidebar works without a current chat',calls[0]==='context_insights'&&snapshots===0&&
     [...picker.options].every(option=>!option.text.startsWith('[本会话]')));
   check('sidebar overview has data',kpi(1)==='480');
   await overviewDrilldowns();
   [...q('insightsSessions').querySelectorAll('button')].find(card=>card.textContent.includes('中文历史会话')).click();
   await until(()=>state().meta.id==='history-thread'&&doc.body.dataset.panelState==='ready');
   check('sidebar opens the chosen chat within the overview',q('insightsView').hidden&&picker.value===fixture.historySource);
   check('drilled chat offers a return to Insights',!q('backToInsights').hidden);
   q('backToInsights').click();await until(()=>!q('insightsView').hidden&&doc.body.dataset.panelState==='ready');
   check('sidebar returns focus to the originating chat',picker.value===overview.value&&q('insightsKpis').children.length===4&&
     doc.activeElement.dataset.source===fixture.historySource);
   return;
 }
 check('standard bridge connects',snapshots===1);
 check('initial host or embedded theme',doc.documentElement.dataset.theme==='dark');
 check('native panel has no manual theme action',!q('theme'));
 if(mediaTheme){
   frame.style.colorScheme='light';
   await until(()=>getComputedStyle(frame).colorScheme==='light' &&
     !frame.contentWindow.matchMedia('(prefers-color-scheme: dark)').matches && doc.documentElement.dataset.theme==='light');
   check('embedded scheme changes when the host sends no theme',frame.contentWindow.getComputedStyle(doc.documentElement).colorScheme==='light');
   hostContext({theme:'dark'});await until(()=>doc.documentElement.dataset.theme==='dark');
 }
 check('official first value',state().summary.current_input===100);
 check('feed starts without request history or browser items',state().view==='activity'&&state().requests.length===0&&state().items.length===0);
 check('visible picker defaults to the named host chat',!picker.disabled&&picker.value===''&&
   picker.selectedOptions[0].text==='[本会话] 当前项目检查');
 check('recent history shows only unique chats without IDs',picker.querySelector('optgroup').label==='最近历史 (2)'&&
   [...picker.options].filter(option=>option.text==='中文历史会话').length===1&&
   [...picker.options].some(option=>option.text.startsWith('未命名聊天 · '))&&
   !picker.textContent.includes('Guardian review')&&!picker.textContent.includes('bbccddff'));
 const bounds=picker.getBoundingClientRect();
 check('picker fits above summary at every viewport',bounds.width>0&&bounds.right<=doc.documentElement.clientWidth&&
   bounds.bottom<q('activityLatest').getBoundingClientRect().top);
 check('live feed opens by default',q('activityTab').getAttribute('aria-selected')==='true'&&!q('activityView').hidden);
 check('summary shows window and failed count',q('activityWindow').textContent==='10.0% · 100'&&q('activityFailures').textContent==='1');
 check('opening with historical failures starts with a quiet baseline',q('newFailures').textContent.endsWith(' 0')&&
   q('newFailures').disabled&&!q('failureSummary').classList.contains('has-failures')&&q('windowCrossing').hidden);
 check('native header and corresponding reply show its own measured output speed',
   q('activityOutputSpeed').textContent==='50.0 tok/s'&&q('activityRows').textContent.includes('50.0 tok/s'));
 check('running turn shows silence duration',q('activityTimeLabel').textContent==='静默时长'&&q('activityTime').textContent.endsWith('s'));
 check('running chat uses active polling',q('liveStatus').textContent.includes('1.5 秒'));
 check('parallel pending calls are visible above the feed',!q('pendingTools').hidden&&
   q('pendingCalls').querySelectorAll('time').length===2&&q('pendingCalls').textContent.includes('fixture pending-a'));
 const firstWait=q('pendingCalls').querySelector('time').textContent, firstData=state();
 const firstSilence=q('activityTime').textContent, firstActivity=q('activityTime').title;
 await until(()=>q('activityTime').textContent!==firstSilence);
 check('silence ticks without a new snapshot',state()===firstData);
 check('tool wait ticks without a new snapshot',firstWait!==q('pendingCalls').querySelector('time').textContent);
 q('activityTurnFailuresCard').click();
 await until(()=>q('activityStatus').textContent.includes('本轮失败')&&q('activityRows').querySelector('.activity-card')===doc.activeElement);
 check('current failures focus the latest result and explain the exit',q('activityTurnFailures').textContent==='1'&&
   doc.activeElement.textContent.includes('退出码 2')&&doc.activeElement.textContent.includes('合成错误'));
 q('activityFailuresCard').click();
 await until(()=>q('activityRows').querySelectorAll('.activity-card').length===1);
 check('failure tile filters the feed',doc.querySelector('[data-filter=failure]').getAttribute('aria-pressed')==='true'&&
   q('activityRows').textContent.includes('fixture-command --fail'));
 q('activitySearch').value='#'+fixture.failureLine;q('activitySearch').dispatchEvent(new frame.contentWindow.Event('input'));
 await until(()=>calls.filter(x=>x==='context_activity').length>=3&&q('activityRows').querySelector('.activity-card'));
 check('search requests a line number',q('activityRows').querySelector('.activity-card')?.dataset.line===String(fixture.failureLine));
 q('activitySearch').value='';q('activitySearch').dispatchEvent(new frame.contentWindow.Event('input'));
 await until(()=>calls.filter(x=>x==='context_activity').length>=4);
 q('overviewTab').click();
 await until(()=>state().view==='history'&&!q('currentCard').closest('[role=tabpanel]').classList.contains('view-pending'));
 check('history loads independently of browser previews',state().requests.length===1&&state().items.length===0);
 check('native overview shows only session statistics',activeTab('overviewTab')&&q('currentCard').getClientRects().length>0);
 const residentButton=q('residencyRows').querySelector('button').id;
 check('rank is available before full tool-output previews',state().tool_residency.outputs===1&&state().items.length===0);
 q(residentButton).click();
 await until(()=>state().view==='browser'&&q('itemRows').querySelector('details[open] .output-sources'));
 check('progressive load locates the exact output in its request',activeTab('browserTab')&&
   q('browserPosition').textContent.startsWith('R1 ·')&&doc.activeElement.closest('details')?.textContent.includes('native-residency-fixture'));
 q('returnResidency').click();
 check('native return focuses the original residency control',activeTab('overviewTab')&&doc.activeElement===q(residentButton));
 const reportTabs=[...doc.querySelectorAll('.report-tabs [role="tab"]')];
 check('native context views are single-click peers of the feed',reportTabs.map(tab=>tab.textContent).join('|')==='实时流|概览|时间线|浏览器|事件');
 for(const name of ['overviewTab','timelineTab','browserTab','eventsTab']){
   q(name).click();
   await until(()=>activeTab(name));
   check('selecting '+name+' shows exactly one panel',activeTab(name));
 }
 check('seven categories',q('categories').children.length===7);
 check('script text remains inert',frame.contentWindow.PWNED===undefined);
 check('no full prompt by default',!doc.body.textContent.includes(fixture.fullBase));
 check('no horizontal overflow',doc.documentElement.scrollWidth<=frame.clientWidth);
 const sidePanel = frame.clientWidth >= 740 && frame.clientWidth <= 850;
 if(sidePanel){
   const columns=selector=>frame.contentWindow.getComputedStyle(doc.querySelector(selector)).gridTemplateColumns.split(' ').length;
   q('overviewTab').click();
   check('three summary cards in Codex side panel',columns('.grid3')===3);
   q('browserTab').click();
   check('category and item columns in Codex side panel',columns('.browser')===2);
 }
 q('overviewTab').click();q('turnSearch').value='t1';q('turnSearch').dispatchEvent(new frame.contentWindow.Event('input'));
 q('turnRows').querySelector('[data-turn="t1"]').click();
 await until(()=>q('replayRows').children.length>0);
 check('native replay reads only the chosen turn and links its metered request',lastActivityArgs.turn_id==='t1'&&q('replayRows').textContent.includes('请求 R1'));
 q('replayRows').querySelector('button').click();q('returnReplay').click();
 check('returning from a request restores its turn replay',activeTab('overviewTab')&&!q('turnReplay').hidden);
 q('replayClose').click();
 q('eventsTab').click();q('eventFilter').value='abort';q('eventFilter').dispatchEvent(new frame.contentWindow.Event('change'));
 q('timelineTab').click();await until(()=>q('timeline').querySelector('.bar'));
 check('timeline fits panel width',Math.abs(q('timeline').viewBox.baseVal.width-q('timeline').clientWidth)<2);
 q('timeline').querySelector('.bar').dispatchEvent(new frame.contentWindow.MouseEvent('click',{bubbles:true}));
 check('timeline click opens the browser tab at that request',activeTab('browserTab')&&doc.activeElement===q('browserTitle'));
 let details=q('itemRows').querySelector('details');details.open=true;details.querySelector('button').click();
 await until(()=>details.querySelector('button').textContent.startsWith('全文已读取'));
 check('lazy read via MCP',details.querySelector('pre').textContent===fixture.fullBase);
 q('browserSnippet').click();
 check('embedded snippet inherits selected request after reading private text',q('snippetDialog').open&&q('snippetScope').textContent.includes('定位 R1'));
 if(mediaTheme){
   Object.defineProperty(frame.contentWindow.navigator,'clipboard',{configurable:true,value:undefined});
   q('snippetCopy').click();
   check('host without downloads or clipboard offers selected portable HTML',q('snippetSave').hidden&&!q('snippetSource').hidden&&
     q('snippetSource').selectionEnd===q('snippetSource').value.length&&q('snippetSource').value.includes('id="snippetData"')&&
     !q('snippetSource').value.includes(fixture.fullBase)&&download===null);
 }else{
   q('snippetSave').click();
   await until(()=>q('snippetStatus').textContent.includes('交给 Codex'));
   const resource=download[0].resource;
   check('host download receives just one sanitized inline file',download.length===1&&download[0].type==='resource'&&
     resource.uri==='file:///context-snippet-R1.html'&&resource.mimeType==='text/html'&&resource.text.includes('id="snippetData"')&&
     !resource.text.includes(fixture.fullBase)&&!resource.text.includes('reportData')&&!resource.text.includes('fixture-command'));
 }
 q('snippetClose').click();
 phase=1;
 await until(()=>state().summary.current_input===240);
 check('new activity resets silence',q('activityTimeLabel').textContent==='静默时长'&&
   q('activityTime').title!==firstActivity&&/^\d+s$/.test(q('activityTime').textContent));
 check('automatic append refresh',snapshots>=2);
 check('an appended reply updates the last speed and the duration-weighted chat rate',
   q('activityOutputSpeed').textContent==='150.0 tok/s'&&q('timeRows').textContent.includes('83.3 tok/s · 2 条回复'));
 check('request and active tab pinned after refresh',activeTab('browserTab')&&q('browserPosition').textContent.startsWith('R1'));
 check('filters survive refresh',q('eventFilter').value==='abort'&&q('turnSearch').value==='t1');
 check('expanded text survives refresh',q('itemRows').querySelector('details')===details&&details.open);
 check('KPI is not duplicated',q('kpis').children.length===6);
 check('patched requests',state().requests.length===2&&state().summary.totals.input_tokens===340);
 check('one completion leaves the other tool waiting',q('pendingCalls').querySelectorAll('time').length===1&&
   q('pendingCalls').textContent.includes('fixture pending-b'));
 q('timelineTab').click();const secondBar=q('timeline').querySelector('.bar[data-step="2"]');
 secondBar.dispatchEvent(new frame.contentWindow.PointerEvent('pointerover',{bubbles:true}));
 check('hover previews without unpinning',q('brief').textContent.includes('R2')&&q('browserPosition').textContent.startsWith('R1'));
 q('timeline').dispatchEvent(new frame.contentWindow.PointerEvent('pointerleave'));
 check('leaving chart restores pinned summary',q('brief').textContent.includes('R1'));
 check('growth compares measured inputs in the same turn',q('timelineGrowth').title.includes('100 → 240')&&!q('timelineGrowth').disabled);
 q('timelineGrowth').click();
 check('growth jumps to the measured request',activeTab('browserTab')&&q('browserPosition').textContent.startsWith('R2'));
 check('native comparison shows official inputs and delta',q('comparisonPair').textContent==='R1 → R2'&&
   q('comparisonInputs').textContent==='输入 100 → 240'&&q('comparisonDelta').textContent==='Δ +140 Token');
 check('schema replacement is visible in both directions',q('itemRows').textContent.includes('new-fixture-tool')&&
   q('itemRows').textContent.includes('old-fixture-tool')&&q('itemCount').textContent==='新增 2 · 移除 1');
 const retired=q('itemRows').querySelector('details[data-index="'+fixture.removedIndex+'"]');
 const readCalls=calls.filter(name=>name==='context_item').length;
 retired.open=true;retired.querySelector('button').click();
 await until(()=>retired.querySelector('button').textContent.startsWith('全文已读取'));
 check('removed item reads original via local MCP on demand',retired.querySelector('pre').textContent.includes('end-of-old-schema')&&
   calls.filter(name=>name==='context_item').length===readCalls+1);
 q('timelineTab').click();q('timeline').querySelector('.bar[data-step="1"]').dispatchEvent(new frame.contentWindow.MouseEvent('click',{bubbles:true}));
 q('timelineTab').click();q('timelinePeak').click();
 check('peak jumps to the measured request',q('timelinePeak').title.includes('240 Token')&&q('browserPosition').textContent.startsWith('R2'));
 q('activityTab').click();
 await until(()=>q('activityRows').querySelectorAll('.activity-card').length===1);
 phase=2;
 await until(()=>q('activityFailures').textContent==='2');
 if(!q('activityUnread').hidden)q('activityUnread').click();
 await until(()=>q('activityRows').querySelectorAll('.activity-card').length===2);
 check('ended turn shows end time',q('activityTimeLabel').textContent==='结束于'&&/^\d{2}:\d{2}:\d{2}$/.test(q('activityTime').textContent));
 check('completed chat reduces polling',q('liveStatus').textContent.includes('12 秒'));
 check('completed turn clears outstanding wait indicators',q('pendingTools').hidden);
 check('new failures refresh the visible feed',q('activityFailures').textContent==='2'&&
   q('activityRows').querySelector('.activity-card').textContent.includes('fixture-mcp'));
 check('live refresh keeps the selected filter',doc.querySelector('[data-filter=failure]').getAttribute('aria-pressed')==='true');
 check('only the failure after opening is highlighted',q('newFailures').textContent.endsWith(' 1')&&q('failureSummary').classList.contains('has-failures'));
 q('newFailures').click();
 await until(()=>q('activityStatus').textContent.includes('新增失败')&&q('activityRows').querySelectorAll('.activity-card').length===1);
 const newCard=q('activityRows').firstElementChild;
 check('new failure leads to the recorded error and result status',newCard.textContent.includes('fixture-mcp')&&newCard.textContent.includes('退出码 3'));
 newCard.querySelector('.history-links button').click();
 await until(()=>q('activityRows').querySelectorAll('.activity-card').length===2);
 check('one click finds previous executions of the same program',q('subjectLabel').textContent.includes('fixture-command')&&q('activityRows').textContent.includes('--fail'));
 q('activityRows').firstElementChild.querySelector('.path-link').click();
 await until(()=>lastActivityArgs.group==='file'&&q('activityRows').querySelector('.activity-card'));
 check('the recorded path links to file activity across the session',q('subjectLabel').textContent.includes('测试.txt')&&q('activityRows').textContent.includes('读取'));
 q('clearSubject').click();q('toolHistory').open=false;
 q('overviewTab').click();q('showSlowTurns').click();
 const tool=q('longestTools').querySelector('[data-line="'+fixture.failureLine+'"]');
 tool.focus();tool.click();
 await until(()=>q('activityRows').querySelector('.activity-card')===doc.activeElement);
 check('slow tool opens its anchored native command, exit code and error',activeTab('activityTab')&&
   lastActivityArgs.anchor===state().tool_intervals.find(s=>s.line===fixture.failureLine).anchor&&
   doc.activeElement.textContent.includes('退出码 2')&&doc.activeElement.textContent.includes('fixture-command --fail')&&
   doc.activeElement.textContent.includes('合成错误'));
 q('returnSlowTurn').click();
 check('native return restores the slow tool in its turn',activeTab('overviewTab')&&q('slowTurn').value==='t1'&&
   doc.activeElement.dataset.line===String(fixture.failureLine));
 q('timelineTab').click();
 const compressionFlag=q('timeline').querySelector('[data-compaction-line]');
 compressionFlag.dispatchEvent(new frame.contentWindow.MouseEvent('click',{bubbles:true}));
 check('native red flag opens pending compression',!q('compactionDetail').hidden&&q('compactBefore').textContent==='240'&&
   q('compactAfterSource').textContent==='等待下一次计量'&&q('compactNotice').textContent.includes('加密记录'));
 q('compactKinds').querySelector('[data-kind="removed"]').click();
 check('native removal list uses the pre-compression contents',q('itemRows').textContent.includes('new-fixture-tool'));
 q('live').click();
 q('livePause').click();let count=snapshots;await wait(1700);
 check('pause stops polling',snapshots===count);
 hostContext({theme:'light'});await until(()=>doc.documentElement.dataset.theme==='light');
 hostContext({locale:'en-US'});await wait(20);
 check('host color change works while paused and survives partial updates',
   frame.contentWindow.getComputedStyle(doc.documentElement).colorScheme==='light'&&snapshots===count);
 hostContext({theme:'dark'});await until(()=>doc.documentElement.dataset.theme==='dark');
 check('host theme switches back without resetting data',state().summary.current_input===240&&snapshots===count);
 q('liveRefresh').click();await until(()=>snapshots>count);await wait(20);
 check('manual refresh while paused',q('livePause').getAttribute('aria-pressed')==='true');
 rejectNext=true;q('liveRefresh').click();await until(()=>q('liveStatus').textContent.includes('synthetic failure'));
 check('error preserves last metrics',state().summary.current_input===240);
 q('liveRefresh').click();await until(()=>!q('liveStatus').textContent.includes('synthetic failure'));
 choose(fixture.historySource);await until(()=>state().summary.current_input===80);
 check('explicit selection loads the other chat',state().meta.id==='history-thread'&&
   picker.selectedOptions[0].text==='中文历史会话');
 let listings=calls.filter(x=>x==='context_sessions').length;
 q('liveRefresh').click();await until(()=>calls.filter(x=>x==='context_sessions').length>listings);await wait(20);
 check('refresh preserves selected history',picker.value===fixture.historySource&&state().meta.id==='history-thread');
 unavailable=true;choose('');await until(()=>doc.body.dataset.panelState==='unbound');
 check('missing identity has no fallback',q('liveStatus').textContent.includes('未找到')&&visiblePanels().length===0);
 choose(fixture.historySource);
 await until(()=>doc.body.dataset.panelState==='ready');
 q('activityTab').click();doc.querySelector('[data-filter=all]').click();
 await until(()=>q('activityRows').textContent.includes('这条活动来自历史聊天。'));
 check('historical activity stays scoped to the selected log',!q('activityRows').textContent.includes('fixture-command'));
 unavailable=false;choose('');await until(()=>state().meta.id==='thread-1'&&doc.body.dataset.panelState==='ready');
 check('choosing the first option returns to the current chat',picker.value===''&&state().summary.current_input===240);
 const overview=[...picker.options].find(option=>option.text==='所有会话 · Insights');
 choose(overview.value);await until(()=>q('insightsKpis').children.length===4);
 check('top selector opens the native overview',!q('insightsView').hidden&&doc.body.dataset.insights==='true');
 check('overview uses a single header with the live controls',q('reportHeading').textContent==='会话汇总'&&
   q('reportTitleRow').contains(q('liveSlot')));
 check('overview counts unique chats and latest cumulative usage',
   kpi(0)==='3'&&kpi(1)==='480'&&q('largestSource').textContent.includes('79.2%'));
 check('overview shows seven daily bars and an eight-week heatmap',
   q('insightsBars').children.length===7&&q('insightsHeat').querySelectorAll('.insights-day').length===56);
 check('trend shows a scale and calendar explains date selection',q('insightsTrendScale').children.length===3&&
   q('insightsTrendScale').lastElementChild.textContent==='0'&&!q('insightsDayHint').hidden);
 check('overview plots recent measured usage',q('insightsBars').querySelectorAll('.insights-bar:not([style*="--fill: 0%"])').length>=2);
 check('overview lists chats before the token ledger',q('insightsSessionCard').compareDocumentPosition(q('insightsTokens'))&Node.DOCUMENT_POSITION_FOLLOWING);
 const compactLayout = frame.contentWindow.innerWidth <= 540;
 check('session row adapts to viewport and keeps an exact token tooltip',
   (frame.contentWindow.getComputedStyle(q('insightsSessionColumns')).display==='none')===compactLayout&&
   [...q('insightsSessions').querySelectorAll('.insights-session-value')].some(value=>value.title==='380 Token'));
 check('overview fits its viewport',doc.documentElement.scrollWidth<=frame.contentWindow.innerWidth);
 await overviewDrilldowns();
 q('insightsRange').value='7';q('insightsRange').dispatchEvent(new frame.contentWindow.Event('change'));
 await until(()=>q('insightsScope').textContent.includes('按计量日期')&&kpi(0)==='2');
 check('metering range shows period totals for metered chats',kpi(1)==='480');
 q('insightsHeat').querySelector('button[data-day="'+fixture.historyDay+'"]').click();
 await until(()=>q('insightsScope').textContent.startsWith(fixture.historyDay+' ·'));
 check('a calendar date updates the usage and session list',kpi(0)==='1'&&kpi(1)==='100'&&
   q('insightsSessions').textContent.includes('中文历史会话')&&q('insightsSessions').textContent.includes(fixture.historyDay)&&!q('insightsDayReset').hidden);
 q('insightsDayReset').click();await until(()=>kpi(0)==='2');
 q('insightsSort').value='tokens';q('insightsSort').dispatchEvent(new frame.contentWindow.Event('change'));
 check('token sorting prioritizes the largest session',q('insightsSessions').firstElementChild.textContent.includes('当前项目检查'));
 q('insightsSearch').value='中文历史';q('insightsSearch').dispatchEvent(new frame.contentWindow.Event('input'));
 check('overview session search narrows the list',q('insightsSessions').children.length===1);
 q('insightsSessions').querySelector('button').click();
 await until(()=>state().meta.id==='history-thread'&&doc.body.dataset.panelState==='ready');
 check('overview chat opens its existing Context report',q('insightsView').hidden&&picker.value===fixture.historySource);
 q('backToInsights').click();await until(()=>doc.body.dataset.insights==='true'&&doc.body.dataset.panelState==='ready');
 check('return restores search, sort and metering scope',q('insightsSearch').value==='中文历史'&&q('insightsSort').value==='tokens'&&
   q('insightsRange').value==='7'&&doc.activeElement.dataset.source===fixture.historySource);
 phase=3;q('activityTab').click();choose('');
 await until(()=>q('insightsView').hidden&&state().meta.id==='thread-1'&&doc.body.dataset.panelState==='ready');
 q('liveRefresh').click();
 await until(()=>!q('windowCrossing').hidden);
 check('a new crossing references the first request reaching 80 percent',q('windowCrossing').textContent.includes('R3'));
 q('windowCrossing').click();
 await until(()=>activeTab('browserTab')&&q('browserPosition').textContent.startsWith('R3'));
 check('the crossing opens the measured request even from a lightweight feed',state().requests.length===4&&state().requests[2].input_tokens===800);
 q('activityFailuresCard').click();
 const originSelector='[data-retry-origin="'+fixture.failureLine+'"]';
 await until(()=>q('activityRows').querySelector(originSelector));
 q('activityRows').querySelector(originSelector).click();
 await until(()=>q('retryRows').querySelector('button'));
 check('live retry history loads only the selected failed command',lastActivityArgs.retry_line===fixture.failureLine&&
   q('retryRows').children.length===1&&q('retryStatus').textContent.includes('成功 1 次'));
 q('firstRetrySuccess').click();
 await until(()=>q('retryEvidenceBody').textContent.includes('fixture retry succeeded'));
 check('retry evidence uses a verified log anchor',lastActivityArgs.anchor&&q('retryEvidenceBody').textContent.includes('退出码 0'));
 phase=4;q('liveRefresh').click();
 await until(()=>q('retryRows').children.length===2&&q('retryStatus').textContent.includes('最近结果 失败'));
 check('an appended failure updates the open chain while keeping the earlier success',
   q('retryStatus').textContent.includes('成功 1 次')&&q('retryEvidenceBody').textContent.includes('fixture retry succeeded'));
 q('closeRetries').click();
 check('closing native retries preserves failure filter and focus',doc.activeElement===q('activityRows').querySelector(originSelector)&&
   q('activityStatus').textContent.includes('累计失败'));
 q('retryFilter').value='succeeded';q('retryFilter').dispatchEvent(new frame.contentWindow.Event('change'));
 await until(()=>q('activityRows').querySelector(originSelector));
 check('recovery filter applies across the entire native failure list',lastActivityArgs.retry_state==='succeeded'&&q('activityRows').children.length===1);
 q('activityTab').click();choose(fixture.historySource);
 await until(()=>state().view==='activity'&&state().meta.id==='history-thread'&&!q('viewLoading').getClientRects().length);
 q('findOpen').focus();q('findOpen').click();q('findQuery').value='R1';q('findGo').click();
 await until(()=>state().view==='browser'&&activeTab('browserTab')&&!q('findDialog').open).catch(e=>{
   throw Error('jump state '+[state().view, state().requests.length,q('findDialog').open,q('findStatus').textContent,
     q('viewLoading').textContent,q('liveStatus').textContent,doc.activeElement?.id,calls.slice(-5)].join(' / '));
 });
 check('native jump from the lightweight feed waits for exact browser data',q('browserPosition').textContent.startsWith('R1 · L'));
 q('findBack').click();check('native jump restores its feed and focused control',activeTab('activityTab')&&doc.activeElement===q('findOpen'));
 q('findOpen').click();q('findQuery').value='L1';q('findGo').click();
 check('native line jump verifies session metadata without full source text',q('lineDialog').open&&q('lineFields').textContent.includes('session_meta'));
 q('lineClose').click();
 check('only allowed local tools',calls.every(x=>['context_snapshot','context_sessions','context_item','context_activity','context_insights','context_search','context_fleet'].includes(x)));
})().catch(e=>checks.push({name:'harness',ok:false,error:e.stack})).finally(()=>{
 const pre=document.createElement('pre');pre.id='panel-check-results';pre.textContent=JSON.stringify(checks);document.body.append(pre);
});
</script></body></html>'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--browser', type=Path, required=True)
    parser.add_argument('--no-sandbox', action='store_true')
    parser.add_argument('--out-dir', type=Path, default=ROOT/'reports')
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='context-panel-test-') as tmp:
        base = Path(tmp)
        day = base/'home'/'sessions'/'2026'/'01'/'01'
        day.mkdir(parents=True)
        path = day/'rollout-fixture.jsonl'
        now = datetime.now(timezone.utc)
        def stamp(row, offset):
            return dict(row, timestamp=(now + timedelta(seconds=offset)).isoformat())

        def reply(key, tokens, duration_ms, offset, text):
            end = int((now + timedelta(seconds=offset)).timestamp() * 1000)
            return stamp(timed_reply(key, tokens, end-duration_ms, end, text=text), offset)

        def schema(name, description):
            return event('response_item', {'type':'additional_tools','tools':[{'name':name, 'description':description}]})

        path.write_bytes(encoded([
            META, context(),
            stamp(event('event_msg', {'type':'task_started', 'turn_id':'t1'}), -125),
            message('user', '</script><script>window.PWNED=true</script>'),
            completed('CommandExecution', 'fixture-command', exit_code=2, status='failed',
                      command=['fixture-command', '--fail'], aggregated_output='合成错误：找不到测试文件',
                      parsed_cmd=[{'type':'read','path':'测试.txt','cmd':'fixture-command --fail'}],
                      duration={'secs': 1, 'nanos': 0}),
            schema('old-fixture-tool', '测试内容' * 150 + 'end-of-old-schema'),
            *[stamp(event('event_msg', {'type':'item_started','turn_id':'t1',
                    'item':{'type':'CommandExecution','id':key,'command':['fixture', key]}}), offset)
              for key, offset in [('pending-a', -120), ('pending-b', -115)]],
            reply('first-message', 100, 2000, -120, '正在检查本地会话的测试记录。'),
            stamp(message('assistant', '正在检查本地会话的测试记录。'), -120),
            stamp(event('response_item', {'type':'function_call_output','call_id':'unpaired-rank',
                                         'output':'native-residency-fixture'}), -120), record(), stamp(tc(), -120),
        ]))
        history_path = day/'rollout-history.jsonl'
        history_meta = event('session_meta', dict(META['payload'], id='history-thread', session_id='history-session', cwd='/archive/项目'))
        historical_usage = u(80)
        history_offset = -3 * 86400
        history_day = (now + timedelta(seconds=history_offset)).astimezone().date().isoformat()
        history_prefix = encoded([history_meta, stamp(context(), history_offset),
                                          reply('historical-message', 40, 2000, history_offset, '这条活动来自历史聊天。'),
                                          stamp(event('response_item', {'type':'function_call', 'name':'read_fixture',
                                                'arguments':'{"cmd":"fixture-lookup"}', 'call_id':'history-call'}), history_offset),
                                          record(value=historical_usage), stamp(tc(historical_usage, historical_usage, 100), history_offset),
                                          stamp(event('compacted', {'replacement_history':[]}), history_offset)], True)
        history_path.write_bytes(history_prefix + encoded([tc(u(999), u(999), 1000)]))
        history_base = {'thread_id':'history-thread', 'end_ordinal_exclusive':7, 'end_byte_offset':len(history_prefix)}
        (day/'rollout-history-copy.jsonl').write_bytes(encoded([
            event('session_meta', dict(history_meta['payload'], history_base=history_base)),
            stamp(event('compacted', {'replacement_history':[]}), history_offset + 86400)]))
        unnamed_meta = event('session_meta', dict(META['payload'], id='unnamed-bbccddff', session_id='unnamed-bbccddff', cwd=None))
        (day/'rollout-unnamed.jsonl').write_bytes(encoded([unnamed_meta]))
        review_meta = event('session_meta', dict(META['payload'], id='review-thread', parent_thread_id='thread-1',
                                                source={'subagent': {'other': 'guardian_review'}}))
        (day/'rollout-review.jsonl').write_bytes(encoded([review_meta]))
        (base/'home'/'session_index.jsonl').write_bytes(encoded([
            {'id': 'thread-1', 'thread_name': '当前项目检查'},
            {'id': 'history-thread', 'thread_name': '中文历史会话'},
            {'id': 'review-thread', 'thread_name': 'Guardian review'},
        ], crlf=True))
        server = Server(base/'home')
        sessions = server.call('context_sessions', {}, {'threadId':'thread-1'})
        history_source = next(row['source_id'] for row in sessions['_meta']['contextLite']['sessions']
                              if row['thread_id'] == 'history-thread')
        historical = server.call('context_snapshot', {'source_id':history_source}, {})
        def snapshots(source_id, base_revision, previous=None, observation=None):
            data = {}
            views = ('activity', 'history', 'browser')
            for view in views:
                selections = [None] + [v + ':' + rev for rev in (base_revision, previous) if rev for v in views]
                for since in selections:
                    args = {'view':view, 'source_id':source_id}
                    if observation:
                        args.update(observation)
                    if since:
                        args['since'] = since
                    data[view + '@' + (since or '')] = server.call('context_snapshot', args, {})
            return data
        history_views = snapshots(history_source, historical['_meta']['contextLite']['revision'])
        history_generation = historical['_meta']['contextLite']['generation']
        history_activity = {kind+':':server.call('context_activity', {'source_id':history_source,
                            'generation':history_generation,'kind':kind}, {}) for kind in ('all','failure','turn_failure')}
        search_hit = server.call('context_search', {'query':'fixture-lookup'}, {})
        anchor = search_hit['_meta']['contextLite']['entries'][0]['anchor']
        history_activity['all:#4'] = server.call('context_activity', {'source_id':history_source,
                  'generation':history_generation, 'query':'#4','anchor':anchor}, {})
        first = server.call('context_snapshot', {}, {'threadId':'thread-1'})
        revision = first['_meta']['contextLite']['revision']
        first_unchanged = server.call('context_snapshot', {'since':revision}, {'threadId':'thread-1'})
        source = first['_meta']['contextLite']['binding']['source_id']
        generation = first['_meta']['contextLite']['generation']
        opened = {'opened_generation':generation, 'opened_line':first['_meta']['contextLite']['report']['summary']['lines']}
        scoped = [snapshots(source, revision)]
        replay = server.call('context_activity', {'source_id':source,'generation':generation,'turn_id':'t1'}, {})
        item = server.call('context_item', {'source_id':source,'index':0,'generation':generation}, {})
        def pages():
            def page(kind, query=''):
                return server.call('context_activity', {'source_id':source, 'generation':generation,
                                                         'kind':kind, 'query':query}, {})
            failure = page('failure')
            line = failure['_meta']['contextLite']['entries'][-1]['line']
            span = next(s for s in first['_meta']['contextLite']['report']['tool_intervals'] if s['line'] == line)
            def activity_page(**options):
                return server.call('context_activity', dict(options, source_id=source, generation=generation), {})
            name = 'fixture-command'
            path_name = r'C:\Users\测试 用户\项目\测试.txt'
            origin = failure['_meta']['contextLite']['entries'][-1]
            retries = activity_page(retry_group=origin['retry_group'], retry_line=line)
            retry_pages = {'retry:' + str(line): retries}
            retry_pages['retry-state:succeeded'] = activity_page(kind='failure', retry_state='succeeded')
            for run in retries['_meta']['contextLite']['entries']:
                query = '#' + str(run['line'])
                retry_pages['all:' + query] = activity_page(kind='all', query=query, anchor=run['anchor'])
            return {'all:':page('all'), 'tool:':page('tool'), 'failure:':failure, 'turn_failure:':page('turn_failure'),
                    **retry_pages,
                    'new-failure':activity_page(kind='failure', failed_after=opened['opened_line']),
                    'program:':activity_page(group='program'), 'file:':activity_page(group='file'),
                    'program:'+name:activity_page(group='program', subject=name, kind='tool'),
                    'file:'+path_name:activity_page(group='file', subject=path_name, kind='tool'),
                    f'failure:#{line}':page('failure', f'#{line}'),
                    f'all:#{line}':server.call('context_activity', {'source_id':source, 'generation':generation,
                                              'query':f'#{line}', 'anchor':span['anchor']}, {})}
        activity = [pages()]
        failure_line = activity[0]['failure:']['_meta']['contextLite']['entries'][0]['line']
        with path.open('ab') as f:
            f.write(encoded([stamp(completed('CommandExecution','pending-a',status='completed'), 0),
                             reply('next-message', 150, 1000, 0, '收到一条新的测试活动。'),
                             stamp(message('assistant', '收到一条新的测试活动。'), 0),
                             schema('new-fixture-tool', '第二版'), record('r2',value=u(240)),stamp(tc(u(240),u(340,80,40,10)),0)]))
        patch = server.call('context_snapshot', {'since':revision}, {'threadId':'thread-1'})
        scoped.append(snapshots(source, patch['_meta']['contextLite']['revision'], revision, opened))
        removed_index = next(row['index'] for row in first['_meta']['contextLite']['report']['items'] if row['category']=='tools')
        removed_item = server.call('context_item', {'source_id':source,'index':removed_index,'generation':generation}, {})
        unchanged = server.call('context_snapshot', {'since':patch['_meta']['contextLite']['revision']}, {'threadId':'thread-1'})
        activity.append(pages())
        with path.open('ab') as f:
            f.write(encoded([completed('CommandExecution', 'fixture-mcp', command=['fixture-command','--fixture-mcp'],
                                       parsed_cmd=[{'type':'read','path':'测试.txt','cmd':'fixture-command --fixture-mcp'}],
                                       exit_code=3, status='failed', aggregated_output='合成调用失败 fixture-mcp'),
                             stamp(event('compacted', {'turn_id':'t1','replacement_history':[
                                 {'type':'compaction','encrypted_content':'local-fixture-cipher'}]}), 3),
                             stamp(event('event_msg', {'type':'task_complete', 'turn_id':'t1','duration_ms':130000}), 5)]))
        live_patch = server.call('context_snapshot', {'since':patch['_meta']['contextLite']['revision']}, {'threadId':'thread-1'})
        latest = server.call('context_snapshot', {}, {'threadId':'thread-1'})
        scoped.append(snapshots(source, latest['_meta']['contextLite']['revision'], patch['_meta']['contextLite']['revision'], opened))
        latest_unchanged = server.call('context_snapshot', {'since':latest['_meta']['contextLite']['revision']},
                                       {'threadId':'thread-1'})
        activity.append(pages())
        data = {'views':scoped, 'historyViews':history_views, 'replay':replay,
                'first':first, 'firstUnchanged':first_unchanged, 'patch':patch,'unchanged':unchanged,
                'activity':activity, 'failureLine':failure_line, 'livePatch':live_patch,
                'latest':latest,'latestUnchanged':latest_unchanged,
                'item':item,'removedIndex':removed_index,'removedItem':removed_item,'fullBase':META['payload']['base_instructions']['text'],
                'sessions':sessions,'unbound':server.call('context_snapshot',{}, {}),
                'historySource':history_source,'history':historical,'historyActivity':history_activity,'searchHit':search_hit,
                'insights':server.call('context_insights', {}, {}), 'historyDay':history_day,
                'recentInsights':server.call('context_insights', {'meter_days':7}, {}),
                'dayInsights':server.call('context_insights', {'meter_date':history_day}, {})}
        with path.open('ab') as f:
            retry = completed('CommandExecution','fixture-retry',command=['fixture-command','--fail'],
                              exit_code=0, aggregated_output='fixture retry succeeded')
            retry['payload'].update(started_at_ms=1767225610000, completed_at_ms=1767225611000)
            f.write(encoded([retry, record('r3',value=u(800)), tc(u(800),u(1140)), record('r4',value=u(900)), tc(u(900),u(2040))]))
        crossing = server.call('context_snapshot', {}, {'threadId':'thread-1'})['_meta']['contextLite']
        scoped.append(snapshots(source, crossing['revision'], latest['_meta']['contextLite']['revision'], opened))
        activity.append(pages())
        with path.open('ab') as f:
            last = completed('CommandExecution','retry-later-failure',command=['fixture-command','--fail'], exit_code=4)
            last['payload'].update(started_at_ms=1767225612000, completed_at_ms=1767225613000)
            f.write(encoded([last]))
        later = server.call('context_snapshot', {}, {'threadId':'thread-1'})['_meta']['contextLite']
        scoped.append(snapshots(source, later['revision'], crossing['revision'], opened))
        activity.append(pages())
        harness_pages = {}
        pair_home = base/'comparison-home'
        pair_day = pair_home/'sessions'/'2026'/'01'/'01'
        pair_day.mkdir(parents=True)
        for key, code in [('case-a', 1), ('case-b', 0)]:
            pair_meta = event('session_meta', dict(META['payload'], id=key, session_id=key))
            (pair_day/('rollout-' + key + '.jsonl')).write_bytes(encoded([pair_meta, context(),
                completed('CommandExecution', key, command=['python3', '-m', 'unittest', 'fixture_suite'], exit_code=code),
                completed('CommandExecution', key+'-alternate', command=['pytest'] if code else ['cargo','test'], exit_code=code)]))
        comparison = Server(pair_home).insights.report(include_phases=True)
        phase_data = {s['source_id']: server.call('context_insights', {'phase_source':s['source_id']}, {})
                      for s in data['insights']['_meta']['contextLite']['sessions']}
        # The fixture host replays a fixed revision while the backing fixture file grows.
        for value in phase_data.values():
            value['_meta']['contextLite']['revision'] = data['insights']['_meta']['contextLite']['revision']
        data['phaseData'] = phase_data
        offline_insights = dict(data['insights']['_meta']['contextLite'])
        offline_insights['sessions'] = [dict(s, phase_points=phase_data[s['source_id']]['_meta']['contextLite']['points'])
                                        for s in offline_insights['sessions']]
        for entrypoint in ('thread', 'global', 'offline'):
            if entrypoint == 'offline':
                fixture = {'entrypoint':entrypoint, 'historyDay':history_day, 'historySource':history_source,
                           'html':render_html(offline_insights), 'taskFixture':comparison}
            else:
                fixture = dict(data, html=panel_html(entrypoint=entrypoint), entrypoint=entrypoint)
            payload = json.dumps(fixture,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
            page = base/f'host-{entrypoint}.html'
            page.write_text(HARNESS.replace('__DATA__',payload),encoding='utf-8')
            harness_pages[entrypoint] = page
        common = [str(args.browser),'--headless','--disable-background-networking','--disable-component-update',
                  '--disable-sync','--no-first-run','--no-default-browser-check','--host-resolver-rules=MAP * ~NOTFOUND',
                  '--user-data-dir='+str(base/'profile')]
        if args.no_sandbox:
            common.append('--no-sandbox')
        results = []
        for entrypoint, page in harness_pages.items():
            for viewport in ('1440,2100','793,1200','480,1100'):
                suffix = viewport.replace(',','x')
                image = args.out_dir/f'panel-{entrypoint}-{suffix}.png'
                proc = subprocess.run(common+['--window-size='+viewport,'--virtual-time-budget=12000','--dump-dom',
                                             '--screenshot='+str(image.resolve()),page.as_uri()],capture_output=True,timeout=45)
                text = proc.stdout.decode('utf-8',errors='replace')
                marker = '<pre id="panel-check-results">'
                if proc.returncode or marker not in text:
                    raise RuntimeError(proc.stderr.decode('utf-8',errors='replace')[-1200:]+'\nNo harness result')
                checks = json.loads(html.unescape(text.split(marker,1)[1].split('</pre>',1)[0]))
                results.append({'entrypoint':entrypoint,'viewport':viewport,'checks':checks})
        (args.out_dir/'panel-checks.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(results,ensure_ascii=False,indent=2))
        return 0 if all(c['ok'] for r in results for c in r['checks']) else 1


if __name__ == '__main__':
    raise SystemExit(main())
