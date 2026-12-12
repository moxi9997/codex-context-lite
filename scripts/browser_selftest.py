#!/usr/bin/env python3
"""Optional offline DOM checks using an already installed Chromium binary.

No package installation, network, WebDriver or local server is needed.
"""
import argparse
import html
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cclite.parser import analyze
from cclite.report import script_json, write_html, write_snippet
from tests.build_fixtures import META, context, message
from tests.test_activity import completed
from tests.test_live import encoded

HARNESS = r'''
<script>
(async()=>{let results=[];
function check(name,fn){try{if(!fn())throw Error('assertion failed');results.push({name,ok:true});}catch(e){results.push({name,ok:false,error:e.message});}}
const el=id=>document.getElementById(id);
const tabs=[...document.querySelectorAll('.report-tabs [role="tab"]')];
function active(id){
  const visible=[...document.querySelectorAll('[role="tabpanel"]')].filter(panel=>panel.getClientRects().length);
  return visible.length===1&&visible[0].id===el(id).getAttribute('aria-controls')&&visible[0].getAttribute('aria-labelledby')===id&&
    tabs.every(tab=>tab.getAttribute('aria-selected')===String(tab.id===id)&&tab.tabIndex===(tab.id===id?0:-1));
}
check('offline report opens directly on overview',()=>active('overviewTab')&&el('kpis').children.length===6);
check('four context tabs sit beside the live feed',()=>tabs.map(tab=>tab.textContent).join('|')==='实时流|概览|时间线|浏览器|事件');
check('only the requested panel is visible on each tab',()=>tabs.every(tab=>{tab.click();return active(tab.id);}));
check('keyboard navigation wraps and supports both endpoints',()=>{
  for(const [from,key,to] of [['eventsTab','ArrowRight','activityTab'],['activityTab','ArrowLeft','eventsTab'],
     ['eventsTab','Home','activityTab'],['activityTab','End','eventsTab'],['eventsTab','ArrowLeft','browserTab']]){
    el(from).dispatchEvent(new KeyboardEvent('keydown',{key,bubbles:true}));
    if(!active(to)||document.activeElement!==el(to))return false;
  }
  return true;
});
for(const [fragment,destination] of [['#eventsCard','eventsTab'],['#timelineCard','timelineTab'],['#browserCard','browserTab'],['#stats','overviewTab']]){
  const changed=new Promise(resolve=>window.addEventListener('hashchange',resolve,{once:true}));location.hash=fragment;await changed;
  check('old offline link '+fragment+' opens its panel',()=>active(destination));
}
el('timelineTab').click();
check('first visit sizes the timeline to its visible panel',()=>el('timeline').querySelector('.bar')&&Math.abs(el('timeline').viewBox.baseVal.width-el('timeline').clientWidth)<2);
check('no injected script',()=>window.PWNED===undefined);
check('seven categories',()=>document.querySelectorAll('#categories .category').length===7);
document.querySelector('#deltaMode').click();check('delta toggle',()=>document.querySelector('#deltaMode').getAttribute('aria-pressed')==='true');
document.querySelector('#totalMode').click();document.querySelector('#turnMode').click();check('turn toggle',()=>document.querySelector('#turnMode').getAttribute('aria-pressed')==='true');
document.querySelector('#stepMode').click();document.querySelector('#timeline .bar').dispatchEvent(new MouseEvent('click',{bubbles:true}));check('request browser linkage',()=>active('browserTab')&&document.activeElement===el('browserTitle')&&el('browserPosition').textContent.startsWith('R'));
el('timelineTab').click();
const flag=document.querySelector('#timeline .flag[data-step]');
check('skill flag links to request',()=>{if(!flag)return false;flag.dispatchEvent(new MouseEvent('click',{bubbles:true}));return document.querySelector('#browserPosition').textContent.startsWith('R'+flag.dataset.step);});
document.querySelector('#live').click();check('live browser',()=>document.querySelector('#browserPosition').textContent.startsWith('Live'));
document.querySelector('#theme').click();check('dark theme',()=>document.documentElement.dataset.theme==='dark');document.querySelector('#theme').click();
el('eventsTab').click();
let filter=document.querySelector('#eventFilter');filter.value='skill';filter.dispatchEvent(new Event('change'));check('event filter',()=>document.querySelector('#eventRows').textContent.includes('技能注入'));
el('eventRows').querySelector('button').click();
check('ordinary event opens its pinned request in the timeline',()=>active('timelineTab')&&el('timeline').querySelector('.bar[aria-pressed="true"]'));
el('eventsTab').click();check('event filter survives tab navigation',()=>filter.value==='skill');filter.value='all';filter.dispatchEvent(new Event('change'));
el('browserTab').click();
let input=document.querySelector('#itemSearch');input.value='impossible search value';input.dispatchEvent(new Event('input'));check('item filter',()=>document.querySelector('#itemRows').textContent.includes('没有可见条目'));input.value='';input.dispatchEvent(new Event('input'));
check('no horizontal page overflow',()=>document.documentElement.scrollWidth<=window.innerWidth);
let transfer=new DataTransfer();transfer.items.add(new File([__FIXTURE__],'fixture.jsonl',{type:'application/jsonl'}));let picker=document.querySelector('#sourceFile');picker.files=transfer.files;picker.dispatchEvent(new Event('change'));
for(let i=0;i<100&&!document.querySelector('#sourceStatus').textContent.startsWith('已选择');i++)await new Promise(resolve=>setTimeout(resolve,10));
check('local file identity',()=>document.querySelector('#sourceStatus').textContent.startsWith('已选择'));
let details=document.querySelector('#itemRows details');details.open=true;details.querySelector('button').click();
for(let i=0;i<100&&!details.querySelector('button').textContent.startsWith('全文已读取');i++)await new Promise(resolve=>setTimeout(resolve,10));
check('lazy full text',()=>details.querySelector('pre').textContent.length>320&&details.querySelector('pre').textContent.includes('SYNTHETIC BASE'));
document.querySelector('#activityTab').click();
check('offline activity cards',()=>document.querySelectorAll('#activityRows .activity-card').length>0&&document.querySelector('#activityTab').getAttribute('aria-selected')==='true');
el('overviewTab').click();
const api=window.ContextReport, original=api.get(), sample=original.requests[0];
const read={...sample,step:1,line:10,context_line:8,window:1000,input_tokens:100,categories_estimate:[40,60,0,0,0,0,0]};
api.update({...original,requests:[read],estimates:{...original.estimates,current:read.categories_estimate},
  summary:{...original.summary,current_input:100,current_window:1000,current_reading:{step:1,line:8,timestamp:sample.timestamp,
    model:'fixture-model',pending_items:2,pending_model:'next-model'},peak:{step:1,line:10,input_tokens:100,window:1000,model:'fixture-model'}}});
check('legend uses measured input while bars use the window',()=>document.querySelector('#currentLegend .pct').textContent.includes('≈40.0%')&&
  document.querySelector('#currentStack .segment').style.width==='4%'&&document.querySelector('#windowRemaining').textContent.includes('90.0%'));
check('current reading distinguishes pending input and model',()=>document.querySelector('#currentSource').textContent.includes('R1 · fixture-model')&&
  document.querySelector('#pendingContext').textContent.includes('新增 2 个可见条目、切换至 next-model'));
document.querySelector('#currentLegend button').click();
check('category opens the same measured snapshot',()=>active('browserTab')&&document.querySelector('#browserPosition').textContent==='R1 · L8');
document.querySelector('#live').click();el('overviewTab').click();document.querySelector('#locatePeak').click();
check('historical peak uses its own window and request',()=>active('timelineTab')&&document.querySelector('#peakReading').textContent.includes('100 / 1,000 · fixture-model')&&
  document.querySelector('#browserPosition').textContent.startsWith('R1'));
const oldFailure={kind:'tool',status:'failed',line:7,updated_line:12,label:'fixture',preview:'first error',turn_id:'scoped'};
api.update({...original,activity:{...original.activity,entries:[],older_failures:[oldFailure],total:301,failures:2,failure_turns:['scoped'],turn_failures:1}});
document.querySelector('#activityTurnFailuresCard').click();
check('offline latest failure opens even outside the preview',()=>document.activeElement?.dataset.line==='7'&&
  document.querySelector('#activityStatus').textContent.includes('最近失败记录'));
el('timelineTab').click();
const measured=(turn,amount,windowSize=1000,model='A')=>({...sample,turn_id:turn,input_tokens:amount,window:windowSize,model,
  categories_estimate:Array(7).fill(0)});
const requests=[measured('a',120),measured('b',800),measured('a',220),measured('b',804),
  {...measured('a',4000),compaction:true},measured('a',900),measured('a',1300,2000),
  measured('a',1600,2000,'B'),measured('a',2000,2000,'B'),measured('b',null),measured('b',3500)]
  .map((r,i)=>({...r,step:i+1,line:(i+1)*10,context_line:i===2?28:(i+1)*10,response_id:'fixture-'+i}));
const boundaries=[{...original.events[0],kind:'model',turn_id:'b',line:24,step:3},
  {...original.events[0],kind:'model',turn_id:'a',line:85,step:9}];
const item=(index,line,category,text,size,end_line=null,extra={})=>({index,line,end_line,category,label:category,
  preview:text,chars:text.length,estimate_tokens:size,turn_id:'a',...extra});
const items=[item(0,1,'system','unchanged',20), item(1,2,'tools','retired schema',60,22),
  item(2,3,'user','repeated content',30,18), item(3,4,'user','repeated content',30,18,{content_ref:2}),
  item(4,12,'inject','transient',200,14), item(5,18,'user','repeated content',30,null,{content_ref:2}),
  item(6,20,'tool','parallel tool <img src=x onerror=alert(1)>',90,null,{turn_id:'b'}),
  item(7,25,'user','new question',14),item(8,29,'assistant','after the measured snapshot',500)];
const fixtureReport={...original,items,requests,events:boundaries};
api.update(fixtureReport);
const peak=document.getElementById('timelinePeak'),growth=document.getElementById('timelineGrowth');
const rowIds=()=>Array.from(el('itemRows').querySelectorAll('details'),d=>Number(d.dataset.index));
const pair=()=>el('comparisonPair').textContent;
check('peak skips compaction-only calls',()=>peak.textContent.includes('R11'));
check('growth respects interleaved turns, windows, compactions and model changes',()=>growth.title.startsWith('R1 → R3')&&growth.textContent.includes('+100'));
el('turnMode').click();growth.click();
check('growth opens the measured pair in Step mode',()=>el('browserPosition').textContent==='R3 · L28'&&
  el('stepMode').getAttribute('aria-pressed')==='true'&&pair()==='R1 → R3'&&el('comparisonInputs').textContent==='输入 120 → 220');
check('brief and browser use parallel turn baseline',()=>el('brief').textContent.includes('相对 R1 Δ +100')&&
  el('comparisonDelta').textContent==='Δ +100 Token'&&document.activeElement===el('changedItems'));
el('timelineTab').click();el('deltaMode').click();
check('delta plot and reference use same pair',()=>el('timeline').querySelector('[data-step="1"] .comparison-base')&&
  el('timeline').querySelector('[data-step="3"] title').textContent.includes('Δ input +100'));
check('unknown input never yields a numeric delta',()=>el('timeline').querySelector('[data-step="11"] title').textContent.includes('Δ input —'));
el('browserTab').click();
check('changes are ranked by absolute estimated size and multiplicity',()=>rowIds().join(',')==='6,1,2,7'&&
  el('itemCount').textContent==='新增 2 · 移除 2'&&el('changesNote').textContent.includes('estimate'));
check('parallel changes identify other turns and escape markup',()=>el('itemRows').textContent.includes('其他轮次')&&
  !el('itemRows').querySelector('img')&&el('itemRows').textContent.includes('<img'));
el('snapshotItems').click();
check('full snapshot badges keep the pinned baseline',()=>Array.from(el('categories').querySelectorAll('.category-diff'))
  .some(b=>b.title.includes('相对 R1'))&&el('snapshotItems').getAttribute('aria-pressed')==='true');
el('changedItems').click();
el('changeCategory').value='tools';el('changeCategory').dispatchEvent(new Event('change'));
el('itemSearch').value='retired';el('itemSearch').dispatchEvent(new Event('input'));
check('changes can be filtered and searched across both endpoints',()=>rowIds().join(',')==='1'&&el('itemCount').textContent==='新增 0 · 移除 1');
const kept=el('itemRows').querySelector('details');kept.open=true;kept.querySelector('summary').focus();
el('overviewTab').click();el('eventsTab').click();el('browserTab').click();
check('returning to browser retains the same request, search and expanded row',()=>pair()==='R1 → R3'&&
  el('itemSearch').value==='retired'&&el('itemRows').querySelector('details')===kept&&kept.open);
kept.querySelector('summary').focus();
const extra={...requests[10],step:12,line:120,context_line:120,response_id:'append',input_tokens:5000};
api.applyPatch({arrays:{requests:{from:requests.length,values:[extra]}}});
check('a larger subsequent growth does not steal a comparison',()=>growth.title.startsWith('R11 → R12')&&pair()==='R1 → R3'&&
  el('changeCategory').value==='tools'&&el('itemSearch').value==='retired'&&rowIds().join(',')==='1');
check('append preserves expanded original and keyboard focus',()=>kept.open&&kept===el('itemRows').querySelector('details')&&
  document.activeElement===kept.querySelector('summary'));
const renumbered=[{...requests[0],response_id:'late',line:1,context_line:1,turn_id:'c'},...requests].map((r,i)=>({...r,step:i+1}));
api.update({...fixtureReport,requests:renumbered});
check('both response IDs survive request renumbering',()=>pair()==='R2 → R4'&&el('brief').textContent.includes('相对 R2 Δ +100')&&kept.isConnected);
api.update({...fixtureReport,source_snapshot:{...original.source_snapshot,generation:'replacement'}});
check('new source clears the historical pair',()=>el('comparisonToolbar').hidden&&el('browserPosition').textContent.startsWith('Live')&&!kept.isConnected);
el('timelineTab').click();
api.update({...original,requests,events:boundaries,summary:{...original.summary,peak:{input_tokens:2000,line:90,window:2000}}});
check('peak locates the official reading when sources differ',()=>peak.textContent.includes('R9'));
api.update({...original,requests:requests.slice(0,3).map(r=>({...r,window:null}))});
check('unknown windows disable growth',()=>growth.disabled);
const equal=[{...requests[0],line:1,context_line:1},{...requests[1],line:90,context_line:90,input_tokens:120}];
const crowded=Array.from({length:64},(_,i)=>item(i,i+2,'tool','visible record '+i,64-i));
api.update({...original,items:crowded,requests:equal,events:[]});
el('timeline').querySelector('.bar[data-step="2"]').dispatchEvent(new MouseEvent('click',{bubbles:true}));
el('changedItems').click();
check('zero measured delta can coexist with visible changes',()=>el('comparisonDelta').textContent==='Δ 0 Token'&&el('itemCount').textContent==='新增 64 · 移除 0');
el('itemsNext').click();
const pageTwo=rowIds().join(',');
api.applyPatch({arrays:{items:{from:crowded.length,values:[item(64,91,'tool','after the reading',500)]}}});
check('incremental append retains the selected page of ranked changes',()=>el('itemPage').textContent==='2 / 2'&&
  el('changeCategory').value===''&&rowIds().length===14&&rowIds().join(',')===pageTwo);
api.update({...original,items:[],requests:equal,events:[]});
check('empty change list keeps an exact zero reading',()=>el('comparisonDelta').textContent==='Δ 0 Token'&&
  el('itemRows').textContent.includes('没有可见条目变化'));
const compression=__COMPRESSION__,pending=__PENDING__;
const kind=k=>el('compactKinds').querySelector('[data-kind="'+k+'"]');
const flagFor=n=>el('timeline').querySelector('[data-compaction-line="'+n+'"]');
pending.path=compression.path;
api.update(pending);
el('timelineTab').click();
flagFor(11).dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
check('keyboard opens red C and announces missing next measurement',()=>!el('compactionDetail').hidden&&
  el('browserTitle').textContent==='压缩前后对比'&&el('compactAfterSource').textContent==='等待下一次计量'&&
  el('compactDelta').textContent==='—'&&document.activeElement===kind('retained'));
check('pending pair uses earlier token count despite late response ID',()=>el('compactBefore').textContent==='520'&&
  el('compactBeforeSource').textContent.includes('model-b · 窗口 2,000')&&!el('compactGroup').hidden);
el('browserSnippet').click();
check('pending compression anchors the last available reading without inventing a comparison',()=>el('snippetDialog').open&&
  el('snippetScope').textContent.includes('定位 R3。'));
el('snippetClose').click();
check('equal copies match once and encrypted summaries have no estimate',()=>kind('retained').textContent.includes('2')&&
  kind('removed').textContent.includes('2')&&kind('replacement').textContent.includes('1')&&
  el('compactNotice').textContent.includes('1 条摘要仅有加密记录')&&!el('browserCard').textContent.includes('fixture-ciphertext'));
kind('later').click();
check('records between consecutive compactions stay with the first event',()=>el('itemRows').textContent.includes('两次压缩之间')&&
  !el('itemRows').textContent.includes('第二次压缩后'));
kind('replacement').click();
const selectedFile=new DataTransfer(); selectedFile.items.add(new File([__COMPRESSION_LOG__],'compression.jsonl',{type:'application/jsonl'}));
picker.files=selectedFile.files;picker.dispatchEvent(new Event('change'));
for(let i=0;i<100&&!el('sourceStatus').textContent.includes('已选择 compression.jsonl');i++)await new Promise(resolve=>setTimeout(resolve,10));
const expanded=el('itemRows').querySelector('details');
expanded.open=true;expanded.querySelector('button').click();
for(let i=0;i<100&&!expanded.querySelector('button').textContent.startsWith('全文已读取');i++)await new Promise(resolve=>setTimeout(resolve,10));
expanded.querySelector('summary').focus();
check('offline re-injected plaintext summary reads the original slot',()=>expanded.querySelector('pre').textContent.endsWith('摘要结尾')&&
  el('itemRows').textContent.includes('可见摘要'));
api.update(compression);
check('append fills pending endpoints without losing selected event or original',()=>el('compactAfter').textContent==='150'&&
  el('compactAfterSource').textContent.includes('model-a · 窗口 1,000')&&el('compactDelta').textContent==='-370'&&
  el('compactDeltaLabel').textContent==='整段观测变化'&&kind('replacement').getAttribute('aria-pressed')==='true'&&
  expanded.isConnected&&expanded.open&&document.activeElement===expanded.querySelector('summary'));
el('compactGroup').value='14';el('compactGroup').dispatchEvent(new Event('change'));kind('later').click();
check('group selector opens the individual second boundary',()=>el('browserPosition').textContent.startsWith('L14')&&
  el('itemRows').textContent.includes('第二次压缩后的消息')&&!el('itemRows').textContent.includes('两次压缩之间'));
el('eventsTab').click();const eventLinks=[...el('eventRows').querySelectorAll('[data-compaction-line]')];
check('both events remain inspectable, shared delta appears once',()=>eventLinks.length===2&&
  eventLinks[0].closest('tr').lastElementChild.textContent==='-370'&&eventLinks[1].closest('tr').lastElementChild.textContent==='—');
eventLinks[0].click();kind('removed').click();
check('event list opens removals from that specific compression',()=>active('browserTab')&&el('browserPosition').textContent.startsWith('L11')&&
  el('itemCount').textContent==='2 项'&&el('itemRows').textContent.includes('原记录'));
el('live').click();
check('Live exits compression detail',()=>el('compactionDetail').hidden&&el('browserPosition').textContent.startsWith('Live'));
const missing={...compression.events.find(e=>e.kind==='compaction'),line:3,step:null,before_step:null,after_step:null,
  before_input:null,after_input:null,delta:null,group_line:3,group_index:1,group_size:1,history_available:false,encrypted_summaries:0};
api.update({...compression,items:[],requests:[],events:[missing]});el('eventRows').querySelector('button').click();kind('removed').click();
check('unmetered missing history opens from event list and displays unknown',()=>el('compactBeforeSource').textContent==='缺少前次计量'&&
  el('compactAfterSource').textContent==='等待下一次计量'&&kind('removed').textContent.includes('—')&&el('itemCount').textContent==='数量未知');
api.update(compression);
const late=compression.requests.find(r=>r.response_id==='late-b');
const target={...late,step:1,line:late.token_count_line,timestamp:late.metered_at??late.timestamp};
check('overview uses response identity despite renumbering',()=>api.openInsightTarget('occupancy',target)&&
  el('browserPosition').textContent.startsWith('R'+late.step+' ·')&&el('browserReading').textContent.includes('model-b · 520 / 2,000'));
check('earlier ID-less link survives the later response ID',()=>api.openInsightTarget('occupancy',{...target,response_id:null})&&
  el('browserPosition').textContent.startsWith('R'+late.step+' ·'));
check('stale overview anchor never pins the wrong request or event',()=>!api.openInsightTarget('occupancy',{...target,window:999})&&
  !api.openInsightTarget('compaction',{...compression.events.find(e=>e.kind==='compaction'),timestamp:'stale'})&&
  el('browserPosition').textContent.startsWith('R'+late.step+' ·'));
const toolWindow=__TOOL_WINDOW__;
api.update(toolWindow);
el('overviewTab').click();
const resident=toolWindow.tool_residency.top[0], originButton='residency-'+resident.source_index+'-last';
check('residency ranks verified sources across snapshots',()=>el('residencyRows').rows.length===3&&
  el('residencyRows').rows[0].textContent.includes('≈1,810')&&el('residencyCoverage').textContent.includes('5 个有正输入计量'));
el(originButton).click();
const residentDetail=el('itemRows').querySelector('details[data-index="'+resident.last.item_index+'"]');
for(let i=0;i<50&&!residentDetail?.querySelector('.source-call');i++)await new Promise(r=>setTimeout(r,10));
check('last residency snapshot reveals the re-injected output and its original call',()=>active('browserTab')&&
  el('browserPosition').textContent.startsWith('R5 ·')&&residentDetail.open&&document.activeElement===residentDetail.querySelector('summary')&&
  residentDetail.querySelector('.output-sources').textContent.includes('压缩历史 L8')&&residentDetail.querySelector('.source-call').textContent.includes('原调用 L4'));
el('returnResidency').click();
check('residency return restores the same endpoint button',()=>active('overviewTab')&&document.activeElement===el(originButton));
const again=()=>{el('eventsTab').click();el('eventRows').querySelector('[data-compaction-line="8"]').click();};
again();
check('post-compaction plot stops at first 80% and uses ordinary request intervals',()=>
  el('compactTrendStatus').textContent.includes('已达 80% · 相隔 2 次')&&el('compactTrendPlot').querySelector('polyline').points.length===3);
el('compactTrendStart').click();
check('post-compaction start opens the measured snapshot',()=>el('browserPosition').textContent.startsWith('R2 ·'));
again();el('compactTrendEnd').click();
check('post-compaction endpoint opens the measured snapshot',()=>el('browserPosition').textContent.startsWith('R4 ·'));
again();el('compactTrendOutputs').click();
check('interval comparison selects tool results at exactly both endpoints',()=>el('comparisonPair').textContent==='R2 → R4'&&
  el('changeCategory').value==='tool'&&el('itemCount').textContent==='新增 2 · 移除 0');
el('overviewTab').click();el('currentLegend').lastElementChild.click();
check('current tool hotspot groups only copies live at this reading',()=>el('itemSort').value==='large'&&
  el('itemRows').rows.length===2&&el('itemRows').textContent.includes('本窗口 2 份')&&el('itemRows').textContent.includes('本窗口 1 份'));
const group=el('itemRows').querySelector('details');
group.open=true;
for(let i=0;i<50&&!group.querySelector('.source-picker');i++)await new Promise(r=>setTimeout(r,10));
const chooseCopy=group.querySelector('.source-picker');
check('rehydrated result identifies the original call and output',()=>chooseCopy.length===2&&
  group.querySelector('.output-sources').textContent.includes('输出 L5')&&group.querySelector('.source-call').textContent.includes('原调用 L4'));
chooseCopy.selectedIndex=1;chooseCopy.dispatchEvent(new Event('change'));
check('same output can be traced to two different calls',()=>group.querySelector('.output-sources').textContent.includes('输出 L12')&&
  group.querySelector('.source-call').textContent.includes('原调用 L11'));
const toolFile=new DataTransfer();toolFile.items.add(new File([__TOOL_LOG__],'tools.jsonl'));
picker.files=toolFile.files;picker.dispatchEvent(new Event('change'));
for(let i=0;i<50&&!el('sourceStatus').textContent.includes('tools.jsonl');i++)await new Promise(r=>setTimeout(r,10));
group.querySelector(':scope > button').click();
for(let i=0;i<50&&!group.querySelector(':scope > button').textContent.includes('已读取');i++)await new Promise(r=>setTimeout(r,10));
check('ranked duplicate reads the selected output beyond its preview',()=>group.querySelector(':scope > pre').textContent.endsWith('完整 A'));
const callDetail=group.querySelector('.source-call');callDetail.open=true;callDetail.querySelector('button').click();
for(let i=0;i<50&&!callDetail.querySelector('button').textContent.includes('已读取');i++)await new Promise(r=>setTimeout(r,10));
check('ranked output opens its actual invocation',()=>callDetail.querySelector('pre').textContent.includes('fixture beta')&&
  callDetail.querySelector('button').textContent.includes('已读取'));
el('activityTab').click();
check('offline concurrent calls freeze at their individual snapshot ages',()=>el('pendingTitle').textContent.includes('快照')&&
  [...el('pendingCalls').querySelectorAll('time')].map(t=>t.textContent).join(',')==='6s,4s');
check('pending calls and trend fit narrow screens',()=>el('pendingTools').scrollWidth<=el('pendingTools').clientWidth+2);
api.update(original);
check('unmetered messages have no invented speed',()=>el('activityOutputSpeed').textContent==='—');
api.update(__OUTPUT_SPEED__);
el('activityTab').click();el('activityFilters').querySelector('[data-filter="all"]').click();
check('offline last reply shows 200 tokens over four seconds',()=>el('activityOutputSpeed').textContent==='50.0 tok/s'&&
  el('outputSpeedCard').title.includes('200 正文 Token / 4.000 秒'));
check('offline speed badges use individual completed messages',()=>el('activityRows').textContent.includes('100.0 tok/s')&&
  el('activityRows').textContent.includes('50.0 tok/s'));
el('overviewTab').click();
check('offline average is 300 tokens over five seconds',()=>el('timeRows').textContent.includes('60.0 tok/s · 2 条回复'));
const diagnosticRequests=Array.from({length:80},(_,i)=>({...sample,step:i+1,line:i*10+10,context_line:i*10+10,
  turn_id:'parallel-'+i,response_id:'diagnostic-'+i,model:i<40?'first':'second',window:i<40?20000:40000,
  compaction:i===2,input_tokens:12000,usage:{...sample.usage,cached_input_tokens:i===1||i===2?0:i===3?null:11000}}));
const turnData={...original.turns[0],turn_id:'parallel-0',duration_ms:6000,ttft_ms:3000,
  output_speed:{tokens_per_second:70},models:['first']};
const spans=[['alpha',100,600],['beta',200,500],['gamma',600,1000]].map(([name,a,b],i)=>({
  name,turn_id:turnData.turn_id,line:i+1,start_ms:Date.parse(turnData.start)+a,end_ms:Date.parse(turnData.start)+b,
  duration_ms:b-a,source:'item',anchor:'tool-'+i}));
const oldTool = {line:1,anchor:'tool-0',turn_id:turnData.turn_id,kind:'tool',label:'alpha',status:'failed',
  command:'fixture --中文',preview:'fixture-error',exit_code:3,duration_ms:500,timestamp:turnData.start};
api.update({...original,requests:diagnosticRequests,items:[],turns:[turnData,{...turnData,turn_id:'another',ttft_ms:1000}],
  events:[{...boundaries[0],line:19,step:2}],tool_intervals:spans,
  activity:{...original.activity,entries:[],older_failures:[],older_slow_tools:[oldTool]}});
el('showSlowTurns').click();
check('slow turns show measured TTFT percentiles and weighted per-turn output speed',()=>!el('slowTurns').hidden&&
  el('ttftDistribution').textContent.includes('P50 1 秒 · P90 3 秒')&&el('slowReading').textContent.includes('70.0 tok/s'));
check('overlapping tool intervals occupy separate lanes and rank by duration',()=>el('toolWaterfall').children.length===3&&
  new Set([...el('toolWaterfall').children].map(n=>n.style.top)).size===2&&el('longestTools').querySelector('.tool-duration').textContent.includes('alpha'));
el('slowSort').value='ttft_ms';el('slowSort').dispatchEvent(new Event('change'));
const slowButton=el('longestTools').querySelector('[data-line="1"]');
slowButton.focus(); const slowTop=window.scrollY; slowButton.click();
check('old slow tool opens its verified record outside the offline preview',()=>active('activityTab')&&
  document.activeElement?.dataset.line==='1'&&el('activityRows').textContent.includes('退出码 3')&&
  el('activityRows').textContent.includes('fixture --中文')&&el('activityRows').textContent.includes('fixture-error'));
el('returnSlowTurn').click();
check('return restores slow turn, sorting, focus and scroll',()=>active('overviewTab')&&el('slowTurn').value===turnData.turn_id&&
  el('slowSort').value==='ttft_ms'&&document.activeElement?.dataset.line==='1'&&Math.abs(window.scrollY-slowTop)<=1);
el('longestTools').querySelector('[data-line="2"]').click();
check('absent offline anchor never opens another tool',()=>!el('activityRows').querySelector('.activity-card')&&
  el('activityRows').textContent.includes('未包含在快照'));
el('returnSlowTurn').click();
el('timelineTab').click();
el('cacheDiagnostics').open=true;el('cacheSort').value='low';el('cacheSort').dispatchEvent(new Event('change'));
check('low cache excludes compaction requests and missing cache counts',()=>el('cacheRows').querySelectorAll('button').length===1&&el('cacheRows').textContent.includes('R2'));
el('cacheRows').querySelector('button').click();
check('cache row locates its bar, adjacent readings and recorded event',()=>el('timeline').querySelector('.bar[aria-pressed="true"]').dataset.step==='2'&&
  el('cacheNearby').textContent.includes('R1 输入')&&el('cacheNearby').textContent.includes('模型切换 L19'));
el('cacheCompare').focus();el('cacheCompare').click();
check('first measurement of a new turn compares across turns including a zero cache reading',()=>active('browserTab')&&
  pair()==='R1 → R2'&&el('cacheBoundaries').textContent.includes('跨轮')&&el('cacheCompareReadings').textContent.includes('缓存输入 11,000 → 0'));
el('returnTimeline').click();
check('return to cache diagnostic restores the selected row and focus',()=>document.activeElement===el('cacheCompare')&&
  el('cacheRows').querySelector('[aria-pressed="true"]').textContent==='R2');
el('turnMode').click();el('deltaMode').click();el('pan').value=7;el('pan').dispatchEvent(new Event('input'));
const oldPan=el('pan').value;
el('compareA').value=5;el('compareB').value=5;el('compareRequests').click();
check('equal endpoints stay on the timeline',()=>active('timelineTab')&&el('compareStatus').textContent.includes('不同'));
el('compareA').value=70;el('compareB').value=5;el('compareRequests').focus();el('compareRequests').click();
check('manual reversed comparison keeps both model windows',()=>active('browserTab')&&el('cacheComparison').hidden&&pair()==='R70 → R5'&&
  el('comparisonWindows').textContent.includes('A second / 窗口 40,000 → B first / 窗口 20,000'));
el('returnTimeline').click();
check('return restores group, pan, delta, pin and keyboard focus',()=>active('timelineTab')&&el('turnMode').getAttribute('aria-pressed')==='true'&&
  el('pan').value===oldPan&&el('deltaMode').getAttribute('aria-pressed')==='true'&&el('browserPosition').textContent.startsWith('R2 ·')&&document.activeElement===el('compareRequests'));
const interleaved=['a','b','a','a','a',null].map((turn_id,i)=>({...diagnosticRequests[i],turn_id,
  model:i<4?'first':'second',window:i<4?20000:40000,usage:{cached_input_tokens:i===3?null:0}}));
api.update({...fixtureReport,requests:interleaved,events:[{...boundaries[0],kind:'compaction',line:35,step:4,history_available:false}]});
el('cacheSort').dispatchEvent(new Event('change'));
const chooseCache=step=>[...el('cacheRows').querySelectorAll('button')].find(b=>b.textContent==='R'+step).click();
chooseCache(1);
check('first valid request clearly explains unavailable cache comparison',()=>el('cacheCompare').disabled&&el('cacheBaseline').textContent.includes('此前没有'));
chooseCache(5);el('cacheCompare').click();
check('interleaved and unmetered steps preserve the closest measured same-turn baseline',()=>pair()==='R1 → R5'&&
  ['同轮','模型切换','窗口变化','1 次压缩'].every(word=>el('cacheBoundaries').textContent.includes(word))&&
  el('comparisonWindows').textContent.includes('缺少替换历史'));
check('visible changes are ordered by magnitude, signed, and marked as estimates',()=>el('cacheTopChanges').children.length===3&&
  ['≈+500','≈+90','≈−60'].every((v,i)=>el('cacheTopChanges').children[i].textContent.includes(v))&&
  el('cacheComparison').textContent.includes('estimate'));
el('returnTimeline').click();chooseCache(6);el('cacheCompare').click();
check('missing owner uses chronological predecessor and labels unknown turn',()=>pair()==='R5 → R6'&&el('cacheBoundaries').textContent.includes('轮次未记录'));
el('returnTimeline').click();
const ratioRequests = [[900,2000],[480,500],[63,null],[40,100]].map(([input_tokens,window],i)=>({
  ...sample, step:i+1, line:100+i, context_line:100+i, turn_id:'ratio', model:'model-'+i, compaction:false,
  response_id:'ratio-'+i, input_tokens, window, categories_estimate:[input_tokens,0,0,0,0,0,0]}));
api.update({...original,requests:ratioRequests,events:[],source_snapshot:{generation:'ratios'},summary:{...original.summary,peak:null}});
el('timelineTab').click(); el('stepMode').click(); el('totalMode').click(); el('occupancyAxis').click();
check('each request uses its own window with a gap for missing metering',()=>el('timeline').textContent.includes('100%')&&
  el('timeline').querySelector('.bar[data-step="1"] title').textContent.includes('45.00%')&&
  el('timeline').querySelector('.bar[data-step="2"] title').textContent.includes('96.00%')&&
  el('timeline').querySelector('.bar[data-step="3"]').dataset.missing==='true');
check('absolute and percentage peaks point to distinct measured requests',()=>el('timelinePeak').textContent.includes('R1')&&el('timelineOccupancyPeak').textContent.includes('R2'));
el('deltaMode').click();
check('occupancy deltas use percentage points and propagate a missing denominator',()=>el('timeline').querySelector('.bar[data-step="2"] title').textContent.includes('+51.00 个百分点')&&
  el('timeline').querySelector('.bar[data-step="4"]').dataset.missing==='true');
el('turnMode').click(); el('totalMode').click();
check('turn uses the member with the highest percentage on the selected axis',()=>el('timeline').querySelector('.bar').dataset.step==='2');
el('inputAxis').click();
check('switching back restores the raw-input turn representative',()=>el('timeline').querySelector('.bar').dataset.step==='1');
const replayRows=Array.from({length:56},(_,i)=>({kind:'user',line:i+1,label:'无计量活动 '+(i+1)}));
api.update({...original,source_snapshot:{generation:'replay'},turns:[{...original.turns[0],turn_id:'without-meter',requests:0,user_preview:'查找本轮提问'}],
  requests:[],events:[],turn_replay:{'without-meter':replayRows}});
el('overviewTab').click(); el('turnSearch').value='本轮提问'; el('turnSearch').dispatchEvent(new Event('input'));
el('turnRows').querySelector('[data-turn]').click();
check('unmetered turns can be searched by question and replayed offline',()=>el('replayTitle').textContent==='查找本轮提问'&&el('replayRows').children.length===40);
el('replayMore').click();
check('replay pages keep chronological order without dropping the last page',()=>el('replayRows').children.length===56&&el('replayRows').lastChild.textContent.includes('活动 56')&&el('replayMore').hidden);
el('replayClose').click();
check('closing replay restores focus to its original turn',()=>document.activeElement.dataset.turn==='without-meter');

const retryTrace=__RETRIES__;
function traceRequest(step,line,ms,input,cached,compaction=false){
  return {...sample,step,line,context_line:line,token_count_line:line,response_id:'trace-'+step,compaction,
    window:100,input_tokens:input,usage:{...sample.usage,input_tokens:input,cached_input_tokens:cached},
    timestamp:new Date(ms).toISOString(),metered_at:new Date(ms).toISOString()};
}
const trace={...retryTrace,source_snapshot:{generation:'selection'},requests:[
  traceRequest(1,2,1050,100,80),traceRequest(2,6,2100,2000,0,true),traceRequest(3,8,2200,null,null),
  traceRequest(4,9,3500,240,60),traceRequest(5,11,4300,200,10)]};
api.update(trace);el('timelineTab').click();el('stepMode').click();
el('rangeFirst').value=4;el('rangeLast').value=1;el('rangeApply').click();
check('reversed range uses inclusive ordinary request coverage and clips overlapping tools once',()=>
  el('rangeFirst').value==='1'&&el('rangeLast').value==='4'&&el('rangeMetrics').textContent.includes('2.45 秒')&&
  el('rangeMetrics').textContent.includes('未缓存输入200覆盖 2 / 3')&&el('timeline').querySelector('.range-band'));
el('capacity').open=true;await new Promise(resolve=>setTimeout(resolve,20));
el('capacityScope').value='range';el('capacityScope').dispatchEvent(new Event('input'));
check('capacity excludes missing readings, exact fit and compaction requests',()=>el('capacityCoverage').textContent.includes('2 / 3')&&
  el('capacityRows').children.length===1&&el('capacityRows').textContent.includes('R4 · L9')&&el('capacityRows').textContent.includes('+140'));
el('capacityPeaks').firstChild.click();
check('first overflow opens its exact original request',()=>active('browserTab')&&el('browserPosition').textContent.startsWith('R4'));
el('returnTimeline').click();el('capacityPreset').value='custom';el('capacityPreset').dispatchEvent(new Event('input'));
el('capacityInput').value=0;el('capacityInput').dispatchEvent(new Event('input'));
check('invalid custom target clears old estimates',()=>el('capacityResult').hidden&&el('capacityCoverage').textContent.includes('大于零'));
el('capacityInput').value=300;el('capacityInput').dispatchEvent(new Event('input'));
check('larger custom target reports zero overflows distinctly',()=>!el('capacityResult').hidden&&el('capacityCoverage').textContent.includes('0 个超过'));
el('rangeList').value='failures';el('rangeList').dispatchEvent(new Event('change'));
check('range failures use the result line',()=>el('rangeEntries').children.length===2);
el('rangeEntries').lastChild.click();await Promise.resolve();
check('range failure returns to the matching activity',()=>active('activityTab')&&el('activityRows').querySelector('[data-line="3"]'));
el('overviewTab').click();el('findingCache').click();
check('cache anomaly opens the measured endpoints across two ordinary requests',()=>active('browserTab')&&
  el('comparisonPair').textContent.includes('R4')&&el('comparisonPair').textContent.includes('R5'));
el('timelineTab').click();el('rangeClear').click();
const traceChart=el('timeline'),bars=traceChart.querySelectorAll('.bar-hit');
const point=i=>{const r=bars[i].getBoundingClientRect();return r.left+r.width/2;};
for(const [type,x] of [['pointerdown',point(1)],['pointermove',point(3)],['pointerup',point(3)]]){
  traceChart.dispatchEvent(new PointerEvent(type,{pointerId:77,isPrimary:true,button:0,buttons:type==='pointerup'?0:1,clientX:x,bubbles:true}));
}
check('horizontal pointer drag selects actual plotted requests',()=>el('rangeFirst').value==='2'&&el('rangeLast').value==='4');
el('timelineSnippet').click();check('export inherits the analyzed range',()=>el('snippetFirst').value==='2'&&el('snippetLast').value==='4');
el('snippetClose').click();el('capacity').open=false;el('rangeAnalysis').open=false;

api.update(__RETRIES__);
el('activityFailuresCard').click(); await Promise.resolve();
el('activityRows').querySelector('[data-retry-origin="3"]').click(); await Promise.resolve();
check('offline retries exclude an overlapping run, an uncertain run, different argv and cwd',()=>
  el('retryRows').querySelectorAll('button').length===4&&el('retryStatus').textContent.includes('成功 1 次')&&
  el('retryStatus').textContent.includes('最近结果 失败 #12')&&el('retryStatus').textContent.includes('2 条并行或先后未明'));
el('firstRetrySuccess').click(); await Promise.resolve();
check('offline first success opens the exact logged result from an earlier turn',()=>
  el('retryEvidenceTitle').textContent.includes('#10')&&el('retryEvidenceBody').textContent.includes('fixture result success')&&
  el('retryEvidenceBody').textContent.includes('退出码 0'));
el('closeRetries').click();
check('return from retries restores the original failure control',()=>el('retryPanel').hidden&&document.activeElement.dataset.retryOrigin==='3');
el('activityRows').querySelector('[data-retry-origin="12"]').click();
check('failed without a confirmed later attempt has an explicit state',()=>el('retryStatus').textContent.includes('尚无可确认')&&el('firstRetrySuccess').hidden);
el('closeRetries').click();
el('retryFilter').value='unseen'; el('retryFilter').dispatchEvent(new Event('change'));
check('failure list can isolate commands with no confirmed retry',()=>el('activityRows').children.length===1&&
  el('activityRows').firstElementChild.dataset.line==='12');
api.update(__HISTORY__);
el('browseToolHistory').click();
el('historyGroup').value='program';el('historyGroup').dispatchEvent(new Event('change'));
el('historyGroups').querySelector('[data-name="git"]').click();
await Promise.resolve();
check('offline program history includes old successful and failed executions',()=>active('activityTab')&&
  el('activityRows').querySelectorAll('.activity-card').length===2&&el('activityRows').textContent.includes('退出码 0')&&
  el('activityRows').textContent.includes('退出码 2')&&el('newFailures').hidden);
el('activityRows').querySelector('.path-link').click();await Promise.resolve();
const history=el('activityRows');
check('offline file history includes the recorded patch and its outcome',()=>history.children.length===3&&
  history.textContent.includes('日志补丁预览')&&history.textContent.includes('+修订')&&
  history.textContent.includes('读取')&&history.textContent.includes('第 2 轮'));
const targetRow=history.lastElementChild;
targetRow.querySelector(':scope > button.history-link').click();await Promise.resolve();
check('offline drilldown targets the original old log row',()=>history.children.length===1&&history.firstElementChild.dataset.line==='3'&&
  !el('returnHistory').hidden&&history.textContent.includes('git show'));
el('returnHistory').click();await Promise.resolve();
check('return from an old log row restores file scope and reading position',()=>history.children.length===3&&
  el('subjectLabel').textContent.includes('文稿.md')&&history.contains(document.activeElement));
el('clearSubject').click();el('toolHistory').open=false;

const feedRow=line=>({kind:'tool',line,label:'fixture '+line,paths:['a.txt'],timestamp:'2026-01-01T12:00:00Z',preview:'',command:''});
const feedRows=Array.from({length:45},(_,i)=>feedRow(i+1));
ContextActivity.useLive(async options=>{
  const filtered=[...feedRows].reverse().filter(r=>options.before_line==null||r.line<options.before_line);
  return {entries:filtered.slice(0,40),count:feedRows.length,head_line:feedRows.length,
    newer_count:feedRows.filter(r=>r.line>(options.after_line??0)).length,next_before_line:filtered.length>40?filtered[39].line:null};
});
function showFeed(){api.update({...original,source_snapshot:{generation:'feed-lock'},activity:{...original.activity,
  total:feedRows.length,latest_line:feedRows.length,revision:feedRows.length}});}
showFeed(); await Promise.resolve();
const anchored=el('activityRows').children[12],openDetail=anchored.querySelector('details');
document.documentElement.style.scrollBehavior='auto';openDetail.open=true;
openDetail.querySelector('summary').focus(); anchored.scrollIntoView({block:'center'});
const readingTop=anchored.getBoundingClientRect().top;
feedRows.push(...Array.from({length:100},(_,i)=>feedRow(i+46)));showFeed();await Promise.resolve();
check('100 arrivals preserve the actual card, expanded details, keyboard focus and reading position',()=>openDetail.open&&
  openDetail.isConnected&&document.activeElement===openDetail.querySelector('summary')&&Math.abs(anchored.getBoundingClientRect().top-readingTop)<=2&&
  el('activityUnread').textContent.includes('100 条')&&el('activityLatest').textContent==='#145');
el('activityUnread').click(); await Promise.resolve();
check('explicitly following resumes at the latest event',()=>el('activityRows').firstChild.dataset.line==='145'&&el('activityUnread').hidden);
api.update(compression);
el('timelineTab').click();
el('compareA').value=1;el('compareB').value=3;el('compareRequests').click();
el('browserSnippet').focus();el('browserSnippet').click();
check('browser export inherits the pinned B and A',()=>el('snippetDialog').open&&el('snippetScope').textContent.includes('R3，对照 R1'));
el('snippetFirst').value=4;el('snippetLast').value=3;el('snippetFirst').dispatchEvent(new Event('input'));
check('reversed export bounds disable both outputs',()=>el('snippetSave').disabled&&el('snippetCopy').disabled);
el('snippetFirst').value=3;el('snippetLast').value=4;el('snippetFirst').dispatchEvent(new Event('input'));
check('export preview counts a remote comparison only once',()=>el('snippetScope').textContent.includes('另含 1 个范围外选点'));
const altered=compression.requests.map(r=>({...r,input_tokens:888888,model:'PRIVATE_SNIPPET_CANARY'}));
api.update({...compression,requests:altered});
let captured,downloadName;
const makeURL=URL.createObjectURL, clickAnchor=HTMLAnchorElement.prototype.click;
URL.createObjectURL=blob=>{captured=blob;return makeURL.call(URL,blob);};
HTMLAnchorElement.prototype.click=function(){downloadName=this.download;};
try{el('snippetSave').click();}finally{URL.createObjectURL=makeURL;HTMLAnchorElement.prototype.click=clickAnchor;}
const portable=await captured.text();
check('live changes cannot alter a pending export and CLI emits identical offline bytes',()=>portable===__EXPECTED_SNIPPET__&&downloadName==='context-snippet-R3.html');
el('snippetClose').click();
check('export closes back to its initiating control',()=>!el('snippetDialog').open&&document.activeElement===el('browserSnippet'));
el('timelineTab').click();el('timelineSnippet').click();
check('timeline offers the same selection without loading original text',()=>el('snippetDialog').open&&el('snippetScope').textContent.includes('R3，对照 R1'));
api.update(original);
check('changing source dismisses the captured export',()=>!el('snippetDialog').open);
// Disjoint residencies, measured overlaps, source jumps and ordered cache evidence.
const originMs=Date.parse('2026-01-02T12:00:00Z');
const iso=ms=>new Date(originMs+ms).toISOString();
const reads=[90,20,95,30,99].map((cached,i)=>({...requests[0],turn_id:'lane',step:i+1,line:(i+1)*5,context_line:(i+1)*5,
  model:i<4?'A':'B',response_id:'meter-'+i,input_tokens:100,window:200,metered_at:iso(i*100),timestamp:iso(i*100),
  compaction:false,usage:{cached_input_tokens:cached,output_tokens:0}}));
const span=(lane,line,a,b)=>({lane,line,turn_id:'lane',start_ms:originMs+a,end_ms:originMs+b});
const laneReport={...original,path:'trace-fixture',requests:reads,
  source_snapshot:{...original.source_snapshot,generation:'lanes'},
  turns:[{...original.turns[0],turn_id:'lane',start:iso(0),end:iso(400)}],summary:{...original.summary,lines:25,current_window:200},
  items:[item(0,1,'system','first',10,9),item(1,1,'tool','same',25,13),item(2,9,'system','second',12)],
  events:[],tool_intervals:[{...span('tool',7,20,80),source:'item',name:'tool'}],untimed_tools:[[8,'lane']],
  phase_intervals:[span('reasoning',6,-20,40),span('reply',12,100,120),span('compaction',9,60,110)],
  log_types:['response_item.message','event_msg.item_completed.ContextCompaction'],
  log_rows:Array.from({length:25},(_,i)=>i===15?null:[Number(i===8),originMs+i]),
  tool_residency:{top:[],sources:[[1,1,'tool',25,[[0,2],[3,4]]]],measured_requests:5,outputs:1,missing_histories:1}};
api.update(laneReport);el('timelineTab').click();el('rangeFirst').value=1;el('rangeLast').value=3;el('rangeApply').click();
el('rangeTrace').click();
check('wall clock clips and unions overlapping lanes, exposes unknown time',()=>el('traceCoverage').textContent.includes('跨度 200 ms · 四轨并集 120 ms · 未观测 80 ms · 缺少起止 1')&&el('traceTracks').children.length===4);
const traceLink=el('traceEntries').querySelector('[data-trace-line="9"]');traceLink.focus();
const beforeScroll=window.scrollY;traceLink.click();
check('wall segment opens the true completion record',()=>el('lineDialog').open&&el('lineTitle').textContent.includes('L9')&&el('lineFields').textContent.includes('item_completed.ContextCompaction'));
el('lineClose').click();await new Promise(r=>setTimeout(r,10));
check('closing source restores focus scroll and range',()=>{
  if (document.activeElement?.dataset.traceLine!=='9'||!el('traceEntries').contains(document.activeElement)||
      Math.abs(window.scrollY-beforeScroll)>=2||el('rangeFirst').value!=='1'||el('rangeLast').value!=='3')
    throw Error('focus '+document.activeElement?.outerHTML.slice(0,160)+' scroll '+window.scrollY+'/'+beforeScroll);
  return true;});
const jumpTo=value=>{el('findOpen').click();el('findQuery').value=value;el('findGo').click();};
document.dispatchEvent(new KeyboardEvent('keydown',{key:'k',ctrlKey:true,bubbles:true}));
check('keyboard opens a visible panel-local jump dialog',()=>el('findDialog').open&&document.activeElement===el('findQuery'));
el('findQuery').value='L16';el('findGo').click();
check('unparsed line does not land on a neighbor',()=>el('findDialog').open&&el('findStatus').textContent.includes('无可定位'));
el('findQuery').value='R2';el('findGo').click();
check('jump selects the exact request from the timeline',()=>active('browserTab')&&el('browserPosition').textContent.startsWith('R2 · L10'));
el('requestTrace').click();
check('request links directly to its own turn clock',()=>active('timelineTab')&&el('traceTurn').value==='lane'&&el('traceCoverage').textContent.includes('跨度 400 ms'));
el('findBack').click();
check('jump back retains the original selection',()=>active('timelineTab')&&el('rangeFirst').value==='1'&&el('rangeLast').value==='3');
jumpTo('目标窗口');el('capacityPreset').value='custom';el('capacityPreset').dispatchEvent(new Event('input'));
el('capacityInput').value=80;el('capacityInput').dispatchEvent(new Event('input'));
el('trimOutput').open=true;await new Promise(r=>setTimeout(r,20));el('trimSource').value='1';el('trimKeep').value=5;el('trimKeep').dispatchEvent(new Event('input'));
check('only observed resident requests are rescued at exact fit',()=>{
  if (el('trimLinks').children.length!==3||[...el('trimLinks').children].map(x=>x.textContent.split(' ')[0]).join(',')!=='R1,R2,R4'||
      !el('trimStatus').textContent.includes('≈60 Token·请求')||reads[1].input_tokens!==100)
    throw Error(el('trimStatus').textContent+' · '+el('trimLinks').textContent);
  return true;});
el('trimKeep').value=26;el('trimKeep').dispatchEvent(new Event('input'));
check('invalid summary budget clears previous results',()=>el('trimLinks').children.length===0&&el('trimStatus').textContent.includes('整数'));
el('cacheIncidents').open=true;await new Promise(r=>setTimeout(r,20));el('incidentRows').firstChild.click();
check('cache incident compares ordered changed header and observed recovery',()=>el('comparisonPair').textContent.includes('R1 → R2')&&
  el('incidentDifference').textContent.includes('替换')&&el('incidentRecovery').textContent.includes('1 个可比请求后恢复 · R3'));
el('timelineTab').click();el('incidentRows').children[1].click();
check('cache recovery stops at a model change',()=>el('incidentRecovery').textContent.includes('停止核对 · 模型切换'));
jumpTo('R2–R4');check('range syntax goes straight to its four-track selection',()=>el('traceScope').value==='range'&&el('traceCoverage').textContent.startsWith('R2–R4'));
el('findBack').click();
jumpTo('失败与重试');check('jump opens the failures workspace',()=>active('activityTab')&&document.querySelector('[data-filter="failure"]').getAttribute('aria-pressed')==='true');
api.update(original);
el('overviewTab').click();
check('v0.7.0 health doctor card renders score grade and compact prescription',()=>{
  el('healthCard').open=true;
  return !el('healthCard').hidden && ['A','B','C','D'].includes(el('healthGrade').textContent) &&
    el('healthDims').children.length===5 && el('healthCompactCmd').textContent.includes('/compact');
});
el('findOpen').click();el('findQuery').value='体检';el('findQuery').dispatchEvent(new Event('input'));
check('v0.7.0 command palette fuzzy highlights matches and supports arrow keys',()=>{
  const hasMark=!!el('findOptions').querySelector('mark');
  el('findQuery').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true}));
  const hasActive=!!el('findOptions').querySelector('button.is-active');
  el('findClose').click();
  return hasMark && hasActive;
});
document.body.focus();
document.dispatchEvent(new KeyboardEvent('keydown',{key:'?',bubbles:true}));
check('v0.7.0 ? opens keyboard shortcuts cheat sheet',()=>{
  const open=el('shortcutsDialog').open;
  el('shortcutsClose').click();
  return open;
});
document.dispatchEvent(new KeyboardEvent('keydown',{key:'3',bubbles:true}));
check('v0.7.0 numeric shortcut 3 switches directly to timeline tab',()=>active('timelineTab'));
const firstBar=el('timeline').querySelector('g.bar[data-step]');
if(firstBar) firstBar.dispatchEvent(new PointerEvent('pointerover',{bubbles:true}));
check('v0.7.0 timeline hover reveals crosshair HUD without redrawing',()=>!el('timelineHud').hidden && el('timelineHud').textContent.includes('R'));
el('timeline').dispatchEvent(new PointerEvent('pointerleave',{bubbles:true}));
check('v0.7.0 timeline leave hides crosshair HUD',()=>el('timelineHud').hidden);
el('exportMd').click();
check('v0.7.0 redacted markdown export masks local user paths by default',()=>{
  const open=el('redactedExportDialog').open;
  const text=el('redactedExportPreview').value;
  el('redactedExportClose').click();
  return open && text.includes('# Codex Context Lite') && !text.includes('/Users/jjianfeng');
});
el('langToggle').click();
check('v0.9.0 bilingual i18n switches UI to English and restores exact Chinese',()=>{
  const enOk = document.documentElement.dataset.lang==='en' && el('overviewTab').textContent==='Overview';
  el('langToggle').click();
  const zhOk = document.documentElement.dataset.lang==='zh' && el('overviewTab').textContent==='概览';
  return enOk && zhOk && !!el('browserSplitter');
});
let pre=document.createElement('pre');pre.id='browser-check-results';pre.textContent=JSON.stringify(results);document.body.append(pre);
})().catch(e=>{let pre=document.createElement('pre');pre.id='browser-check-results';pre.textContent=JSON.stringify([{name:'harness',ok:false,error:e.stack}]);document.body.append(pre)});
</script>
'''


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--browser',type=Path,required=True,help='Existing Chromium/headless-shell executable')
    p.add_argument('--no-sandbox',action='store_true',help='For restricted local test environments only')
    p.add_argument('--report',type=Path,help='Optional real report to screenshot after fixture checks')
    p.add_argument('--out-dir',type=Path,default=ROOT/'reports')
    args=p.parse_args()
    args.out_dir.mkdir(parents=True,exist_ok=True)
    fixture=ROOT/'tests'/'fixtures'/'hostile.jsonl'
    source=json.dumps(fixture.read_text(encoding='utf-8'),ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e')
    results=[]
    with tempfile.TemporaryDirectory(prefix='context-browser-') as tmp:
        tmp=Path(tmp);report=tmp/'fixture.html';write_html(analyze(fixture),report)
        comparison=fixture.with_name('compaction-comparison.jsonl')
        portable_dir=tmp/'迁移 副本'
        portable_dir.mkdir()
        portable=portable_dir/'已改名.html'
        write_snippet(analyze(comparison),portable,target=3,base=1,bounds=(3,4))
        partial=tmp/'pending.jsonl'
        partial.write_bytes(b''.join(comparison.read_bytes().splitlines(keepends=True)[:14]))
        tools=fixture.with_name('tool-window.jsonl')
        history = tmp/'history.jsonl'
        parsed = [{'type':'read', 'path':'文稿.md', 'cmd':'git show'}]
        history.write_bytes(encoded([META, context(),
            completed('CommandExecution', 'first', command=['git','show'], parsed_cmd=parsed, exit_code=0),
            context('second'), completed('CommandExecution','second-read','second', command=['git','show'], parsed_cmd=parsed, exit_code=2),
            completed('FileChange','change','second', changes={'文稿.md':{'type':'update','unified_diff':'@@\n-初稿\n+修订'}}, status='completed'),
            *(message('user','later') for _ in range(205))]))
        harness=(HARNESS.replace('__EXPECTED_SNIPPET__', script_json(portable.read_text(encoding='utf-8')))
                 .replace('__FIXTURE__', source).replace('__COMPRESSION__', script_json(analyze(comparison)))
                 .replace('__HISTORY__', script_json(analyze(history)))
                 .replace('__RETRIES__', script_json(analyze(fixture.with_name('command-retries.jsonl'))))
                 .replace('__OUTPUT_SPEED__', script_json(analyze(fixture.with_name('output-speed.jsonl'))))
                 .replace('__TOOL_WINDOW__', script_json(analyze(tools))).replace('__TOOL_LOG__', script_json(tools.read_bytes().decode('utf-8')))
                 .replace('__PENDING__', script_json(analyze(partial)))
                 .replace('__COMPRESSION_LOG__', script_json(comparison.read_bytes().decode('utf-8'))))
        report.write_text(report.read_text(encoding='utf-8').replace('</body>',harness+'</body>'),encoding='utf-8')
        common=[str(args.browser),'--headless','--disable-background-networking','--disable-component-update','--disable-sync','--no-first-run','--no-default-browser-check','--host-resolver-rules=MAP * ~NOTFOUND','--user-data-dir='+str(tmp/'profile')]
        if args.no_sandbox:common.append('--no-sandbox')
        for size in ['1440,2100','390,844']:
            proc=subprocess.run(common+['--window-size='+size,'--virtual-time-budget=5000','--dump-dom',report.resolve().as_uri()],capture_output=True,timeout=60)
            text=proc.stdout.decode('utf-8',errors='replace')
            marker='<pre id="browser-check-results">'
            if proc.returncode or marker not in text:
                raise RuntimeError('Headless Chromium failed: '+proc.stderr.decode('utf-8',errors='replace')[-1500:])
            checks=json.loads(html.unescape(text.split(marker,1)[1].split('</pre>',1)[0]))
            results.append({'viewport':size,'checks':checks})
        for fragment,step,line in [('',3,9),('#r-1',1,6),('#r-999',3,9)]:
            proc=subprocess.run(common+['--window-size=800,720','--dump-dom',portable.as_uri()+fragment],
                                capture_output=True,timeout=30)
            dom=proc.stdout.decode('utf-8',errors='replace')
            exact=(f'<h2 id="readingTitle" tabindex="-1">请求 R{step} ·' in dom and
                   f'<p id="position" class="muted">快照 L{line} ·' in dom)
            if fragment=='#r-999':
                exact=exact and 'id="missingAnchor" role="status">此定位点未收录' in dom
            results.append({'fragment':fragment,'checks':[{'name':'relocated standalone snippet opens at its exact anchor',
                                                          'ok':proc.returncode==0 and exact}]})
        long_report=analyze(comparison)
        long_report['requests']=[dict(long_report['requests'][0],step=i,line=2*i) for i in range(1,96)]
        paged=tmp/'large-snippet.html'
        write_snippet(long_report,paged,target=80,base=3,bounds=(1,95))
        interactions="""<script>(async()=>{
          const el=id=>document.getElementById(id);
          const at=(step,page)=>el('readingTitle').textContent.startsWith('请求 R'+step+' ·')&&
            el('page').textContent===page+' / 3'&&el('requests').querySelector('[aria-current=true] a')?.hash==='#r-'+step;
          const clickHash=a=>new Promise(resolve=>{window.addEventListener('hashchange',resolve,{once:true});a.click();});
          let ok=at(80,2);
          await clickHash(el('baseLink'));ok=ok&&at(3,1);
          el('next').click();el('next').click();
          await clickHash(el('requests').querySelector('a[href="#r-91"]'));
          ok=ok&&el('readingTitle').textContent==='请求 R91'&&el('page').textContent==='3 / 3';
          await clickHash(el('targetLink'));ok=ok&&at(80,2);
          document.body.dataset.anchorTest=String(ok);
        })();</script>"""
        paged.write_text(paged.read_text(encoding='utf-8').replace('</body>',interactions+'</body>'),encoding='utf-8')
        proc=subprocess.run(common+['--virtual-time-budget=2000','--dump-dom',paged.as_uri()],capture_output=True,timeout=30)
        results.append({'checks':[{'name':'standalone links restore both exact anchors across pages',
                                  'ok':proc.returncode==0 and b'data-anchor-test="true"' in proc.stdout}]})
        if args.report:
            # Exercise a real archived failure through the rendered controls as well
            # as the synthetic fixtures. Emit only line numbers and outcome counts.
            verify = """<script>(async()=>{
              const el=id=>document.getElementById(id), result={};
              try {
                const a=window.ContextReport.get().activity;
                const rows=['older_history','older_failures','older_slow_tools','entries'].flatMap(key=>a?.[key]||[]);
                const origin=rows.find(r=>r.retry_state==='succeeded');
                if(origin) {
                  el('activityFailuresCard').click();
                  el('activitySearch').value='#'+origin.line;el('activitySearch').dispatchEvent(new Event('input'));
                  const target=()=>el('activityRows').querySelector('[data-retry-origin="'+origin.line+'"]');
                  for(let i=0;i<100&&!target();i++)await new Promise(r=>setTimeout(r,10));
                  target().click();el('firstRetrySuccess').click();
                  if(!el('retryEvidenceBody').textContent.includes('成功')||el('retryEvidence').hidden)throw Error('success evidence unavailable');
                  result.failure_line=origin.line;result.success_line=Number(el('firstRetrySuccess').textContent.split('#')[1]);
                  el('closeRetries').click();
                  if(document.activeElement!==target())throw Error('failure focus was lost');
                  result.verified=true;
                } else result.skipped='no matched success';
                const report=window.ContextReport.get(), historical=report.requests[1731];
                const req=historical?.input_tokens===448590&&historical.window===475000 ? historical : report.requests[report.summary.peak?.step-1];
                if(req && req.step>12 && req.step+2<=report.requests.length) {
                  el('findOpen').click();el('findQuery').value='R'+req.step;el('findGo').click();
                  if(!el('browserPosition').textContent.startsWith('R'+req.step+' · L'))throw Error('peak request jump');
                  el('requestTrace').click();
                  if(el('traceTurn').value!==req.turn_id)throw Error('turn clock');
                  el('rangeFirst').value=req.step-12;el('rangeLast').value=req.step+2;el('rangeApply').click();el('rangeTrace').click();
                  result.peak_step=req.step;result.wall=el('traceCoverage').textContent;
                  el('traceLane').value='compaction';el('traceLane').dispatchEvent(new Event('change'));
                  const mark=el('traceEntries').firstElementChild;
                  if(mark) {
                    mark.focus();const top=window.scrollY;mark.click();
                    result.compaction_source=el('lineTitle').textContent;
                    if(!el('lineFields').textContent.includes('item_completed.ContextCompaction'))throw Error('wrong compaction record');
                    el('lineClose').click();await new Promise(r=>setTimeout(r,20));
                    if(document.activeElement?.dataset.traceLine!==mark.dataset.traceLine||Math.abs(window.scrollY-top)>1||
                      Number(el('rangeFirst').value)!==req.step-12)throw Error('wall return lost its source or range');
                    result.trace_return=true;
                  }
                  if(req.input_tokens===448590 && req.step===1732 && !(result.trace_return&&result.compaction_source.includes('12924')&&
                     result.wall.includes('482,429 ms')&&result.wall.includes('328,294 ms')))throw Error('historical wall union');
                  const top=report.tool_residency?.top[0];
                  if(top) {
                    el('overviewTab').click();el('residencyRows').firstElementChild.lastElementChild.lastElementChild.click();
                    el('capacityScope').value='all';el('capacityScope').dispatchEvent(new Event('input'));
                    el('capacityPreset').value='custom';el('capacityPreset').dispatchEvent(new Event('input'));
                    el('capacityInput').value=Math.max(1, req.input_tokens-1);el('capacityInput').dispatchEvent(new Event('input'));
                    el('trimKeep').value=0;el('trimKeep').dispatchEvent(new Event('input'));
                    result.residency={line:top.line,requests:top.requests,token_requests:top.token_requests_estimate};
                    if(!el('trimStatus').textContent.includes(top.requests+' 个可验证请求'))throw Error('residency scope');
                    if(req===historical && top.line===9286 && !(top.requests===488&&el('trimLinks').textContent.includes('R1732')))throw Error('residency crossing');
                  }
                  el('cacheIncidents').open=true;await new Promise(r=>setTimeout(r,20));
                  const incident=el('incidentRows').firstElementChild;
                  if(incident) {
                    result.cache_incident=incident.textContent;incident.click();
                    if(!el('incidentDifference').textContent||!el('incidentRecovery').textContent)throw Error('cache evidence');
                  }
                }
              } catch(e){ result.error=e.message; }
              const pre=document.createElement('pre');pre.id='real-retry-check';pre.textContent=JSON.stringify(result);document.body.replaceChildren(pre);
            })();</script>"""
            real = tmp/'real-retry.html'
            real.write_text(args.report.read_text(encoding='utf-8').replace('</body>', verify+'</body>'), encoding='utf-8')
            proc=subprocess.run(common+['--window-size=960,1200','--virtual-time-budget=5000','--dump-dom',real.as_uri()],
                                capture_output=True,timeout=75)
            marker='<pre id="real-retry-check">'
            dom=proc.stdout.decode('utf-8',errors='replace')
            if proc.returncode or marker not in dom:
                raise RuntimeError('Real report did not finish its offline retry check')
            check=json.loads(html.unescape(dom.split(marker,1)[1].split('</pre>',1)[0]))
            if 'error' in check: raise RuntimeError(check['error'])
            (args.out_dir/'retry-browser-check.json').write_text(json.dumps(check,indent=2),encoding='utf-8')
            proc=subprocess.run(common+['--window-size=1440,2100','--virtual-time-budget=2000','--screenshot='+str((args.out_dir/'context-preview.png').resolve()),args.report.resolve().as_uri()],capture_output=True,timeout=60)
            if proc.returncode:raise RuntimeError(proc.stderr.decode('utf-8',errors='replace')[-1500:])
    (args.out_dir/'browser-checks.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(results,ensure_ascii=False,indent=2))
    return 0 if all(c['ok'] for r in results for c in r['checks']) else 1


if __name__=='__main__':
    raise SystemExit(main())
