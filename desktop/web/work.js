import {projects} from './projects.js';
import {prose} from './prose.js';
import {bookmark,returnTo} from './scroll.js';
import {stem,manuscript,changeStatus,choiceLabel,scheduleReceipt,revisionSummary} from './receipts.js';
import {$,el,row,button,patch} from './view.js';

export const active = task => task.state==='active' || task.state==='paused';
export const taskKey = task => ({task:task.id,revision:task.revision});
export const nameOf = task => task.target?.split('/').at(-1) || task.goal;
export const status = task => task.pending ? '待核' : task.validation==='conflict' ? '核对有冲突' :
  task.state==='paused' ? '已暂停' : task.state==='done' ? '已交付' :
  task.state==='stopped' ? '已终止' : task.question ? '等补充' :
  task.schedule && !task.schedule.owner ? '已排期' : '进行中';
const checks = {verified:'已核对',pending:'待核',unverified:'未独立核对',conflict:'有冲突'};
const events = {model:'请求',write:'写入',read:'读取',verify:'回读',validation:'内容核对',
  change:'改口',memory:'约定',start:'开始',stop:'终止',pause:'暂停',resume:'接续',cancel:'取消',material:'材料',
  schedule:'登记排期',claim:'领取任务',receipt:'核对回执',hold:'暂停后台',release:'恢复后台'};
const results = {unknown:'结果未知',accepted:'已受理',matched:'已匹配',completed:'已完成',
  late:'迟到',failed:'失败',observed:'已读取',reconciled:'已补核',denied:'未获准',stale:'版本已过期',
  not_sent:'未发送',rate_limit_exceeded:'请求受限',insufficient_quota:'额度不足',...checks};
const fileKey = task => JSON.stringify([task.thread,task.id,task.revision,task.artifact]);
export function localTime(value) {
  if (!value) return '未提供';
  const date=new Date(typeof value==='number'?value*1000:value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString('zh-CN',{hour12:false});
}

function nextStep(task) {
  if (task.next==='已记下改动，等待明确继续，原件未动')return revisionSummary(task);
  return task.schedule && task.next==='等待到期 '+task.schedule.due ?
    '等待到期 '+localTime(task.schedule.due)+'（本机时间）' : task.next;
}

// Render plain tabular results only when parsing loses no cells. Downloads and
// the original-text view always use the exact content received from the service.
function tableFor(text) {
  if (!text.includes('\n') || !text.includes(',')) return;
  const rows = [];
  let quoted=false,cell='',fields=[];
  for (let i=0;i<text.length;i++) {
    const ch=text[i];
    if (ch==='"') {
      if (quoted && text[i+1]==='"') {cell+='"';i++}
      else if (quoted && [',','\r','\n',undefined].includes(text[i+1])) quoted=false;
      else if (!quoted && !cell) quoted=true;
      else return;
    } else if (!quoted && (ch===',' || ch==='\n')) {
      fields.push(cell);
      cell='';
      if (ch==='\n') {rows.push(fields);fields=[]}
    } else if (ch!=='\r' || quoted) cell+=ch;
  }
  if (quoted) return;
  if (fields.length || cell) rows.push([...fields,cell]);
  if (rows.length<2 || rows.length>500 || rows[0].length<2 || rows[0].length>32 ||
      rows.some(r=>r.length!==rows[0].length)) return;
  const scroll=el('div','table');
  const table=el('table');
  rows.forEach((fields,i)=>{
    const tr=el('tr');
    for (const field of fields) tr.append(el(i?'td':'th','literal',field));
    table.append(tr);
  });
  scroll.append(table);
  scroll.tabIndex=0;
  return scroll;
}
function preview(file,previous) {
  const content=el('div','sheet');
  const table=tableFor(file.text);
  const reading=!table && /\.md$/i.test(file.name) && prose(file.text,previous);
  if(reading)reading.classList.add('manuscript');
  content.append(table || reading || manuscript(file.text,previous));
  return content;
}
function download(file) {
  const link=el('a');
  link.href=URL.createObjectURL(new Blob([file.text], {type:'text/plain;charset=utf-8'}));
  link.download=file.name;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
}
function showChecks(panel,task) {
  const list=el('div','checks');
  for (const [name,result] of Object.entries(task.checks || {})) {
    list.append(row(el('span','',name),el('span',result==='verified'?'accent':'muted',checks[result] || result)));
  }
  if (list.childElementCount) panel.append(el('h3','','核对情况'),list);
}
function showChanges(panel,task) {
  for (const item of task.changes || []) {
    panel.append(el('p','literal',item.source),
      el('p','muted','第 '+item.revision+' 版'+(item.affected?.length ? ' · 影响 '+item.affected.join('、') : '')));
  }
}
export function workspace(ctx) {
  // Browsing an earlier task never binds the next outgoing message.
  const list=()=>ctx.state.unified?.work ?? [...ctx.state.tasks].reverse();
  const selection=()=>ctx.current.draft.choice || ctx.current.selection;
  function selected() {
    const match=selection();
    if (match) return list().find(t=>t.id===match.task && t.revision===match.revision);
    if (ctx.state.unified?.choice.length) return;
    const unfinished=list().filter(t=>active(t) || t.pending);
    return unfinished.length===1 ? unfinished[0] : unfinished.find(t=>t.pending || t.state==='active');
  }
  function preparedAnswer() {
    const {selection,draft}=ctx.current;
    if(draft.choice)return draft.choice;
    // Legacy questions without an identity can be cleared in this page only.
    const answer=selection?.answer;
    if(answer && answer.edit===draft.seq && answer.text===draft.text)return answer;
  }
  function forSend() {
    const match=selection();
    if(!match)return {};
    const {task,revision,choiceMessage}=match;
    return choiceMessage ? {task,revision,choiceMessage} : {task,revision};
  }
  function control(op,task) {
    ctx.close();
    return ctx.act(op,taskKey(task),undefined,task.thread);
  }
  async function read(task,op,host,build) {
    const thread=task.thread || ctx.state.thread;
    const valid=()=>host.isConnected && list().some(t=>fileKey(t)===fileKey(task));
    host.textContent='正在读取…';
    try {
      const data=await api.action({op,thread,args:{task:task.id}});
      if (!host.isConnected) return;
      if (!valid() || op==='artifact' && (data.sha256!==task.artifact || data.name!==nameOf(task)) ||
          op==='history' && data.events.some(e=>e.task && e.task!==task.id || e.revision>task.revision)) {
        host.textContent='版本已变化，请重新打开。';
        return;
      }
      host.replaceChildren();
      build(data);
    } catch(error) {
      host.replaceChildren(el('p','',error.message),button('重新读取',()=>read(task,op,host,build)));
    }
  }
  const library=projects(ctx,{list,openFile,history});
  const paper=$('#reader'), input=$('.compose textarea');
  const narrow=matchMedia('(max-width:899px)');
  const tabs=['read','source','basis'];
  const positions=new Map();
  let lastFile, reading, pageKind='read', desktopOpen=true, overlay=false, rendered, opener;
  const visible=()=>!!reading && (narrow.matches?overlay:desktopOpen);
  const here=task=>visible() && task.id===reading.id;
  const key=()=>JSON.stringify([reading.thread,reading.id,pageKind]);
  function remember() {
    if(!reading || paper.hidden)return;
    const panel=$('#page');
    if(panel.readingWidth && panel.readingWidth!==panel.clientWidth)return;
    positions.set(key(),panel.readingWidth && panel.scrollTop ? bookmark(panel) : panel.scrollTop);
  }
  function restore(panel) {
    if(!panel.isConnected || paper.hidden)return;
    const saved=positions.get(key()) || 0;
    if(typeof saved==='number')panel.scrollTop=saved;
    else returnTo(panel,saved);
  }
  const reflow=new ResizeObserver(([{target:panel}])=>{
    if(!panel.clientWidth || panel.readingWidth===panel.clientWidth)return;
    panel.readingWidth=panel.clientWidth;
    restore(panel);
  });
  function showPage(task,kind) {
    reflow.disconnect();
    pageKind=kind;
    rendered=JSON.stringify(task);
    const panel=$('#page').cloneNode(false);
    $('#page').replaceWith(panel);
    $('#filename').textContent=nameOf(task);
    for (const id of tabs) {
      const tab=$('#'+id);
      tab.hidden=!task.artifact && id!=='basis';
      tab.setAttribute('aria-pressed',String(id===kind));
      tab.onclick=()=>{if(pageKind!==id){remember();showPage(reading,id)}};
    }
    const save=$('#download');
    save.disabled=true;
    save.hidden=kind==='basis';
    save.onclick=null;
    if(kind==='basis')showHistory(task,panel);
    else read(task,'artifact',panel,file=>{
      save.disabled=false;
      save.onclick=()=>download(file);
      if(kind==='source')panel.append(el('p','literal raw',file.text));
      else manuscriptPage(task,panel,file);
      if(panel.querySelector('.manuscript,.raw')) {
        panel.readingWidth=panel.clientWidth;
        panel.addEventListener('scroll',remember);
        reflow.observe(panel);
      }
      restore(panel);
    });
    restore(panel);
  }
  function display() {
    paper.hidden=!visible();
    paper.inert=paper.hidden;
    // A narrow window can hide the same paper without reopening its page.
    if(lastFile && (!reading || lastFile.id!==reading.id || lastFile.owner!==reading.thread ||
        lastFile.target!==reading.target))lastFile=null;
    $('main').inert=overlay || !$('.shade').hidden;
    $('#rail').inert=overlay;
    const reopen=$('#reopen');
    reopen.hidden=!reading || visible();
    if(reading) {
      reopen.querySelector('span').textContent=visible()?'':stem(nameOf(reading));
      reopen.setAttribute('aria-label','打开'+nameOf(reading));
      reopen.title=nameOf(reading);
      $('#folder').textContent=(ctx.state.unified?.projects || []).filter(p=>!p.archived && p.tasks.includes(reading.id)).map(p=>p.name).join('、');
      if(visible() && rendered!==JSON.stringify(reading)) {
        showPage(reading,reading.artifact?pageKind:'basis');
      }
    }
    // A completed file belongs to its original answer. Folding or switching
    // the reader must immediately restore that link, even without a new message.
    for(const actions of document.querySelectorAll('.messages .actions')) {
      actions.hidden=actions.draft ? draftHasEntry(actions.task) : visible() && actions.task===reading.id;
    }
    library.render(visible()?reading?.id:undefined);
  }
  function open(task,kind) {
    remember();
    const trigger=document.activeElement;
    opener=trigger.closest('dialog')?null:trigger;
    ctx.close();
    ctx.dismissRail();
    reading=task;
    if(narrow.matches)overlay=true;
    else desktopOpen=true;
    pageKind=kind;
    rendered=null;
    render();
    if(overlay)$('#fold').focus({preventScroll:true});
    else input.focus({preventScroll:true});
  }
  function openFile(task=selected()) {open(task,'read')}
  function history(task=selected()) {open(task,'basis')}
  $('#reopen').onclick=()=>open(reading,pageKind);
  function fold() {
    remember();
    overlay=false;
    if(!narrow.matches)desktopOpen=false;
    render();
    const target=opener?.isConnected && opener.offsetWidth && !opener.closest('[inert]')?opener:input;
    target.focus({preventScroll:true});
  }
  $('#fold').onclick=fold;
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape' && !event.defaultPrevented && !event.isComposing && !event.repeat &&
       !$('dialog').open && visible() && $('.shade').hidden) {
      event.preventDefault();
      fold();
    }
  });
  narrow.onchange=()=>{
    if(!ctx.current)return;
    const active=paper.contains(document.activeElement);
    overlay=false;
    render();
    if(active && paper.hidden)input.focus({preventScroll:true});
  };
  function manuscriptPage(task,host,file) {
    const conflict=task.validation==='conflict' || Object.values(task.checks || {}).includes('conflict');
    const note=conflict?'核对有冲突，请先查看依据。':task.pending?'上一步还需核对，当前显示上次保存的文件。':
      task.state==='paused'?'草稿已保存':task.state==='done'?'已交付':'已保存的稿件';
    const previous=lastFile?.text;
    lastFile={id:task.id,owner:task.thread,target:task.target,text:file.text};
    host.append(el('p','paper-status '+(conflict || task.pending?'attention':'muted'),note),preview(file,previous));
    if(task.changes?.length) {
      const change=el('div','change');
      host.append(change);
      read(task,'history',change,({events})=>{
        const {tone,label}=changeStatus(task,events);
        if(tone==='attention' && !conflict) {
          change.append(el('p',tone,label),el('p','literal',task.changes.at(-1).source));
        }
        restore(host);
      });
    }
  }
  function showHistory(task,panel) {
    panel.append(el('h3','',nameOf(task)+' · 第 '+task.revision+' 版'),
      el('p','literal',task.goal),el('p','accent',nextStep(task)));
    if (task.source) panel.append(el('p','muted','材料 · '+(task.material?.name || '原材料')));
    const latest=el('p');
    if (task.changes?.length) {
      panel.append(el('h3','','改口记录'),latest);
      showChanges(panel,task);
    }
    showChecks(panel,task);
    panel.append(el('h3','','执行记录'));
    const host=el('div','timeline');
    panel.append(host);
    read(task,'history',host,({events:items})=>{
      if (task.changes?.length && task.artifact) {
        const {tone,label}=changeStatus(task,items);
        latest.className=tone;
        latest.textContent=label;
      }
      if (!items.length) host.textContent='暂无记录。';
      for (const item of [...items].reverse()) {
        const point=el('section');
        point.append(el('p','muted',localTime(item.at)+' · '+(item.trigger==='heartbeat'?'后台':'前台')+
          ' · '+(events[item.kind] || '其他操作')+' · '+(results[item.result] || '结果未核实')));
        let reason=item.reason || '';
        if (item.kind==='schedule' && reason.startsWith('等待到期 ')) {
          const due=reason.slice(5);
          const receipt=scheduleReceipt({text:reason,due,until:item.until},ctx.openPanel);
          if(receipt)point.append(receipt);
          reason=receipt?'':'等待到期 '+localTime(due)+'（本机时间）';
        } else if (item.result==='denied' || item.kind==='receipt') {
          reason='';
        } else if (item.kind==='write' || item.kind==='read') {
          reason=reason.replaceAll(task.target,nameOf(task));
          if (task.source) reason=reason.replaceAll(task.source,task.material?.name || '所选材料');
        }
        if (reason) point.append(el('p','literal',reason));
        if (item.checked?.length) point.append(el('p','muted','模型自述 · '+item.checked.join('、')));
        for (const id of item.memory?.included || []) {
          const memory=ctx.state.memories.find(entry=>entry.id===id);
          point.append(el('p','muted','采用约定 · '+(memory?.text || '原文不可用')));
          if (memory?.quote) point.append(el('p','literal','来自「'+memory.quote+'」'));
        }
        if (item.dispatch) point.append(el('p','muted',({attempted:'已尝试发送',responded:'收到服务应答',
          unknown:'是否发送未知',not_sent:'未发送'})[item.dispatch] || item.dispatch));
        host.append(point);
      }
      restore(panel);
    });
  }
  function terminate(task) {
    const panel=ctx.openPanel('终止这件工作？');
    panel.append(el('p','',nameOf(task)+' · '+task.goal),
      el('p','muted','终止后不能继续这一件。已写出的文件保留，已经发出的请求可能计入用量。'),
      row(button('终止这件工作',()=>control('stop',task),'stop','primary')));
  }
  function choose(item,answer) {
    const draft=ctx.current.draft;
    const generated=preparedAnswer();
    ctx.current.selection=item ? taskKey(item) : null;
    if(answer && (generated || !draft.text)) {
      if(answer.message) {
        ctx.current.selection=null;
        draft.edit(answer.text,{...taskKey(item),choiceMessage:answer.message});
      } else {
        draft.edit(answer.text);
        ctx.current.selection.answer={...answer,edit:draft.seq};
      }
    } else if(generated) draft.edit('');
    ctx.close();
    render();
    $('.compose textarea').focus();
  }
  function resume(task,text) {
    input.focus({preventScroll:true});
    ctx.send({...taskKey(task),text});
  }
  function tasks() {
    const panel=ctx.openPanel('工作与成果');
    if (!list().length) panel.append(el('p','muted','暂时没有工作或成果。'));
    for (const item of list()) {
      const section=el('section','record');
      section.append(el('h3','',nameOf(item)+' · '+status(item)),el('p','literal',item.goal));
      if (active(item) && item.next) section.append(el('p','muted',nextStep(item)));
      const actions=row();
      if (active(item)) actions.append(button('选中这件',()=>choose(item)));
      if (item.artifact) actions.append(button('查看成果',()=>openFile(item),'paper'));
      actions.append(button('查看依据',()=>history(item)));
      if (item.state==='active') actions.append(button('暂停',()=>control('pause',item)));
      if (active(item)) actions.append(button('终止',()=>terminate(item)));
      section.append(actions);
      panel.append(section);
    }
  }
  function draftHasEntry(id) {
    return reading?.id===id || selected()?.id===id;
  }
  function draftLink(task) {
    const actions=el('div','actions');
    actions.task=task.id;
    actions.draft=true;
    actions.hidden=draftHasEntry(task.id);
    actions.append(button('打开'+nameOf(task),()=>openFile(task),'paper','accent'));
    return actions;
  }
  function taskLine(task) {
    const strip=el('div','task-line');
    if (task.state==='active' && !task.pending && !task.question && !task.schedule) strip.classList.add('active');
    const name=el('strong','truncate',stem(nameOf(task)));
    name.title=task.goal;
    const identity=row(name,el('span',active(task)||task.pending?'attention':'muted',status(task)));
    identity.className='identity';
    const actions=el('div','actions');
    if (task.pending) actions.append(button('核对原动作',()=>control('reconcile',task),'history','primary'));
    else if (task.state==='paused') {
      const title=stem(nameOf(task));
      const label=visible() && !here(task)?'继续写'+title:'继续';
      // The service can resolve an explicit name in this syntax. Arbitrary
      // punctuation and pending ordinal answers must use the selection itself.
      const text=ctx.state.unified?.choice.length || !/^[\w\p{Script=Han}-]+$/u.test(title)?'继续':label;
      const play=button('',()=>resume(task,text),'play','primary');
      play.append(el('span','truncate',label));
      play.title=label;
      actions.append(play);
    }
    else if (task.state==='active') actions.append(button('暂停',()=>control('pause',task),'pause','pause'));
    actions.task=task.id;
    if (task.state==='done' || !here(task)) {
      if (task.state==='done')actions.hidden=here(task);
      if (task.artifact) actions.append(button('查看成果',()=>openFile(task),'paper','accent'));
      actions.append(button('查看依据',()=>history(task)));
    }
    strip.append(identity,actions);
    return strip;
  }
  function askWhich() {
    const {choice:tasks,choiceMessage}=ctx.state.unified;
    const shared=tasks.every(t=>t.goal===tasks[0].goal);
    const content=el('div');
    if(shared)content.append(el('p','muted literal',tasks[0].goal));
    const choices=el('ol','candidates');
    for (const [index,task] of tasks.entries()) {
      const item=el('li');
      const pick=button('',()=>choose(task,{message:choiceMessage,text:'第'+(index+1)+'个'}));
      pick.append(el('span','',choiceLabel({material:task.material?.name,document:nameOf(task)})));
      if(!shared)pick.append(el('span','literal muted',task.goal));
      item.append(pick);
      choices.append(item);
    }
    content.append(choices);
    return content;
  }
  function render() {
    const {state}=ctx;
    const task=selected();
    $('#collection').disabled=false;
    if (reading) {
      const updated=list().find(t=>t.id===reading.id && t.thread===reading.thread);
      // open() saved the old paper before switching keys. Until showPage()
      // runs, the panel on screen still belongs to that old paper.
      if (updated && rendered && JSON.stringify(updated)!==rendered)remember();
      if (!updated) {
        overlay=false;
        rendered=null;
        $('#page').replaceChildren();
        $('#download').onclick=null;
      }
      reading=updated;
    } else {
      const recent=state.messages.findLast(m=>m.task && m.role==='assistant');
      const target=task?.artifact?task:list().find(t=>t.id===recent?.task && t.artifact && t.state==='done');
      if(target)reading=target;
    }
    display();
    $('#collection').onclick=tasks;
    const input=$('.compose textarea');
    input.placeholder=task ? '补充或修改要求…' : state.messages.length ? '继续聊…' : '想聊点什么？';
    const chosen=selection();
    patch($('#work'),[task,chosen,visible() && reading?.id],box=>{
      if (chosen && !task) {
        box.append(row(el('span','attention','原工作已变化，请重新选取。'),button('取消选中',()=>choose(null))));
        return;
      }
      if (!task) return;
      const line=taskLine(task);
      if (chosen) line.querySelector('.identity').append(button('取消选中',()=>choose(null),'close','icon'));
      box.append(line);
    });
  }
  return {render,forSend,tasks,history,openFile,list,choose,taskLine,draftLink,askWhich};
}
