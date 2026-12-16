import {conversation,resizeSheet} from './scroll.js';
import {rail} from './menu.js';
import {$,el,row,button,patch,unique} from './view.js';
import {messageBody,choiceHistory,choiceLabel} from './receipts.js';
import {prose} from './prose.js';
import {permissions} from './permission.js';
import {controls} from './controls.js';
import {workspace} from './work.js';
import {Draft} from './drafts.js';

const input = $('textarea');
const dialog = $('dialog');
const records = new Map();
let state, current, closing, closeBlocked, exited, polling;
let latestRead = 0, latestControl;

// Reserve the illustration's space only for a new conversation. Typing never
// moves the composer, and a restored draft never replays the illustration.
const drawing=$('.conversation figure');
input.addEventListener('input',()=>drawing.classList.add('faded'),{once:true});
function welcome() {
  if (input.value || current.draft.text || state.unified?.drafts?.length || state.materials.length ||
      state.unified?.projects?.length || drawing.classList.contains('faded'))return;
  import('./fibres.js').then(({engraving})=>{
    if(!document.body.classList.contains('working') && !input.value) drawing.append(engraving());
  }).catch(()=>{ /* The illustration is optional. */ });
}
const busy = new Map();
const jobLabels = {ask:'等待回复',login:'等待浏览器授权',grant:'正在处理…',schedule:'正在登记排期…'};

const dismissRail=rail();
const ctx = {dismissRail,get state(){return state},get current(){return current},openPanel,act,notice,send,exit,
  close:()=>dialog.close()};
const work = workspace(ctx);
const options = controls(ctx,work);
const grants = permissions(ctx,options);

function updateInput() {
  if (!current) return;
  updateCloseWarning();
  const d = current.draft;
  const visible = current.posted?.seq === d.seq ? '' : d.text;
  const restored = input.value !== visible && !composing;
  if (restored) input.value = visible;
  if (input.lastValue !== input.value || input.lastWidth !== input.clientWidth) {
    const follow=atBottom();
    input.lastValue=input.value;
    input.lastWidth=input.clientWidth;
    input.style.height = '0px';
    input.style.height = input.scrollHeight + 'px';
    // Assigning a saved value moves the caret to the end without revealing it.
    // Leave manual scrolling and selection alone during typing and polling.
    if (restored) input.scrollTop = input.scrollHeight;
    if (follow) followLog();
  }
  $('.send').disabled = !visible.trim() || !!d.conflict || !!current.submitting || !!closing;
  const pending = state.savePending;
  const saved = pending ? '草稿已保存' : '已保存';
  $('#draft').textContent = d.error || d.conflict ? '' :
    d.saving || d.dirty ? '保存中' : visible ? saved : '';
  if (!pending) current.saveError = '';
  patch($('#unsaved'),[current.id,d.error,d.conflict,closeBlocked,pending,current.saveError],box=>{
    const held = closeBlocked && (d.error || d.conflict) ? '草稿尚未保存，窗口会保留。' : '';
    const result = pending==='memory' ? (held ? '工作结果也未保存。' : '结果尚未保存，请保留窗口。') :
      pending==='backup' ? '结果已暂存，尚未写入主文件。' : '';
    if (d.conflict) {
      box.append(el('span','','本机还有另一版草稿。'+held+result),button('比较草稿',()=>{
        const panel = openPanel('核对草稿');
        panel.append(el('h3','','本次输入'),el('p','literal',d.text),el('h3','','本机已保存'),
          el('p','literal',d.conflict.text));
        const choose = mine => {dialog.close();d.resolve(mine);input.focus()};
        panel.append(row(button('保存本次输入',()=>choose(true),'','primary'),
          button('采用本机版本',()=>choose(false))));
      }));
    } else if (d.error) {
      box.append(el('span','',d.error+held+result),button('重试保存',()=>d.flush().catch(()=>{})));
    } else if (pending) {
      const request=unique('save',current.id);
      const retry=button('重试保存结果',async()=>{
        retry.disabled=true;
        try {
          await api.action(request);
          await refresh();
        } catch (error) {
          current.saveError=error.message;
          updateInput();
        } finally {
          retry.disabled=false;
        }
      });
      box.append(el('span','',result+(current.saveError || '')),retry);
    }
  });
}

dialog.addEventListener('input',event=>{
  if (event.target.matches('textarea, input:not([type=checkbox],[type=search])')) {
    dialog.unsaved=true;
    updateCloseWarning();
  }
});
dialog.addEventListener('close',updateCloseWarning);
function openPanel(title) {
  dismissRail();
  dialog.unsaved=false;
  updateCloseWarning();
  $('#title').textContent = title;
  $('#problem').replaceChildren();
  // Each opening owns its nodes. A late receipt must never populate a new dialog.
  const panel = $('#details').cloneNode(false);
  $('#details').replaceWith(panel);
  if (!dialog.open) dialog.showModal();
  else $('#dismiss').focus({preventScroll:true});
  dialog.scrollTop = 0;
  return panel;
}
$('#dismiss').onclick = ()=>dialog.close();
function notice(record, text='', retry, label='重试') {
  record.notice = text;
  record.retry = retry;
  record.label = label;
  if (record !== current) return;
  const box = $('#notice');
  box.replaceChildren();
  if (!text) return;
  box.append(el('span','',text));
  if (retry) box.append(button(label,retry));
  box.append(button('收起提示',()=>notice(record),'close','icon'));
}
function failure(error, record=current, retry) {
  if (record===current && dialog.open) {
    $('#problem').replaceChildren(el('p','',error.message));
    if (retry) $('#problem').append(button('重试',retry));
  } else if (record) notice(record,error.message,retry);
}

// Never infer a different operation after losing a receipt. Manual retry
// retains the same body and id, including the original thread and revision.
async function perform(request, done, record=current, panel=dialog.open && $('#details')) {
  const {id,op} = request;
  const control = op==='hold' || op==='release';
  const stale = ()=>control && (exited || id!==latestControl);
  const stillHere=()=>!panel || (record===current && dialog.open && panel.isConnected);
  if (busy.has(id) || stale()) return;
  busy.set(id,request);
  if (record===current) {
    notice(record);
    renderProgress();
  }
  try {
    const data = await api.action(request);
    if (control) {
      // A receipt describes the original decision. Only announce it if still current.
      if (stale()) return;
      await refresh();
      if (stale() || state.worker.held!==(op==='hold')) return;
    }
    if (record.uncertain?.id===id) record.uncertain=null;
    if (done && stillHere()) done(data);
    if (!control && !exited) await refresh();
    if (stillHere()) return data;
  } catch (error) {
    if (op==='ask' && error.code==='offline') record.uncertain=request;
    if (control && !stale()) await refresh();
    if (stale() || !stillHere()) return;
    const retry = error.code==='offline' ? ()=>perform(request,done,record,panel) : null;
    if (!panel && dialog.open) notice(record,error.message,retry);
    else failure(error,record,retry);
  } finally {
    busy.delete(id);
    if (!exited && record===current) renderProgress();
  }
}
function act(op, args={}, done, thread=current.id) {
  const record = current;
  const request = unique(op,thread,args);
  if (op==='hold' || op==='release') latestControl=request.id;
  return perform(request, data=>{
    if (record!==current) return;
    if (done) done(data);
    else if (data.text) notice(record,data.text);
  },record);
}
function running() {
  const ids = new Set(state.jobs.map(j=>j.id));
  const pending = [...busy.values()].filter(x=>x.thread===state.thread && !ids.has(x.id) && jobLabels[x.op]);
  return [...pending,...state.jobs.filter(j=>j.state==='running')];
}
function renderProgress() {
  const follow=atBottom();
  const jobs = running();
  patch($('#pending'),jobs.map(j=>j.id), box=>{
    for (const job of jobs) {
      const stop = button('停止等待',()=>act('cancel',{job:job.id}),'stop','stop');
      box.append(row(el('span','',jobLabels[job.op] || '正在处理'),stop));
    }
  });
  if (follow) followLog();
}
function receive(data) {
  const follow=atBottom();
  const change = data.thread !== current?.id;
  if (change && composing) return;
  if (!records.has(data.thread)) {
    const record = {id:data.thread};
    record.draft = new Draft(record.id,data.draft,()=>{
      if (record===current) updateInput();
      else updateCloseWarning();
    });
    records.set(data.thread,record);
  }
  current = records.get(data.thread);
  state = data;
  current.draft.observe(data.draft);
  if (change && input.value) {
    const saved=current.draft.text;
    current.draft.edit(saved ? saved+'\n'+input.value : input.value);
  }
  const posted = data.jobs.find(j=>j.id===current.posted?.id);
  grants.accepted(posted);
  if (posted && posted.state!=='running') {
    if (posted.state==='done' && current.selection===current.posted.selection) current.selection=null;
    current.posted = null;
  }
  const lastJob = data.jobs.at(-1);
  if (lastJob && lastJob.state!=='running' && current.lastJob !== lastJob.id) {
    current.lastJob = lastJob.id;
    if (lastJob.review) notice(current,lastJob.error?.message || '已停止等待。',options.review,'查看原话');
    else if (lastJob.error) notice(current,lastJob.error.message);
  }
  if (change) {
    notice(current,current.notice,current.retry,current.label);
    if (current.draft.dirty && !current.draft.conflict) current.draft.flush().catch(()=>{});
  }
  const working = !!(data.messages.length || work.list().length || data.proposal);
  document.body.classList.toggle('working',working);
  $('.messages').hidden = !working;
  if(change && !working)welcome();
  $('#mode').hidden = data.mode !== 'simulation';
  $('#account span').textContent = data.account.authorized ? '连接与用量' :
    data.account.renewable ? '连接待续期' : '连接 ChatGPT';
  input.disabled = false;
  if (!data.sameHistory) {
    work.render();
    renderMessages();
    renderProgress();
  }
  options.render();
  grants.render();
  updateInput();
  if (change || follow) followLog();
  if (change) input.focus({preventScroll:true});
  if (data.closing && data.closing!==closing) saveForClose(data.closing);
  if (!data.closing && closing && closing!=='exiting') lock(false);
}
async function refresh(since='') {
  if (exited) return;
  const sequence = ++latestRead;
  const request = {op:'state',thread:current?.id,args:{unified:true,since}};
  try {
    const data = await api.action(request);
    if (sequence!==latestRead || exited || request.thread && data.thread!==request.thread) return;
    if (data.sameHistory && (!since || since!==state?.cursor || since!==data.cursor)) {
      if (since) return refresh();
      return;
    }
    $('#connection').hidden = true;
    receive(data.sameHistory ? {...state,...data} : data);
    return true;
  } catch (error) {
    if (sequence!==latestRead || exited) return;
    if (!error.code) throw error;
    disconnected(error);
  }
}
function disconnected(error) {
  const bar = $('#connection');
  bar.hidden = false;
  patch(bar,error.message,box=>box.append(el('span','',error.message),button('重新连接',connect)));
}
function lock(value) {
  closing = value;
  input.readOnly = !!value;
  updateInput();
}
async function flushAll() {
  await Promise.all([...records.values()].map(record=>record.draft.flush()));
}
async function exit() {
  lock('exiting');
  try {
    await flushAll();
    await api.action(unique('exit',current.id,{confirm:true}));
    exited=true;
    clearInterval(polling);
    sessionStorage.removeItem('synapse-page');
    dialog.close();
    document.body.replaceChildren(el('p','farewell','Synapse 已退出，可以关闭窗口。'));
  } catch(error) {
    failure(error);
    lock(false);
  }
}
function hasUnsaved() {
  return state?.savePending==='memory' || (!current && !!input.value) ||
    (dialog.open && dialog.unsaved) || [...records.values()].some(({draft})=>
    draft.dirty || draft.conflict || draft.saving);
}
function updateCloseWarning() {
  if (exited) return;
  const root=document.documentElement;
  if (hasUnsaved()) {
    root.removeAttribute('data-close-recovered');
  } else if (closeBlocked) {
    closeBlocked=false;
    root.setAttribute('data-close-recovered','');
  }
}
async function saveForClose(key) {
  document.documentElement.removeAttribute('data-close-recovered');
  lock(key);
  let ok = false;
  try {
    if (!(dialog.open && dialog.unsaved)) await flushAll();
    // The user can start editing a dialog before the last draft receipt arrives.
    ok = !hasUnsaved();
  } catch {
    // The failing editor already shows the reason and recovery controls.
  }
  if (!ok) {
    if (dialog.open && dialog.unsaved) $('#problem').textContent='请先保存或关闭这里的编辑内容，再关闭窗口。';
    closeBlocked=true;
    updateInput();
  } else if (running().length) notice(current,'前台还在工作，请先停止等待。');
  try {
    await api.action(unique('closeReady',current.id,{closing:key,ok}));
  } catch (error) {
    failure(error);
    lock(false);
  }
}
window.addEventListener('beforeunload',event=>{
  if (hasUnsaved()) {
    event.preventDefault();
    event.returnValue = true;
  }
});

const log=$('.messages');
const {atBottom,followLog,restore}=conversation(log);
resizeSheet($('#reader'));
let articles=new Map();
function renderMessages() {
  const choices=state.unified?.choice;
  const choiceMessage=state.unified?.choiceMessage;
  const tasks=new Map(work.list().map(t=>[t.id,t]));
  const lastAnswer=new Map();
  for (const m of state.messages) {
    if (m.role==='assistant' && m.task) lastAnswer.set(m.task,m);
  }
  // Older services only identify a live question by its last message.
  // Never infer past answers from the present list of work.
  const question=choices?.length && (choiceMessage
    ? state.messages.find(m=>m.id===choiceMessage)
    : state.messages.at(-1));
  const next=new Map();
  for (const [i,m] of state.messages.entries()) {
    const key=JSON.stringify([state.thread,m.id ?? i,m.role]);
    const mine=m.role==='user';
    let item=articles.get(key);
    if (!item) {
      item=mine ? el('p','mine literal') : el('div','answer');
      item.setAttribute('role','article');
      item.setAttribute('aria-label',mine?'我':'Synapse');
    }
    next.set(key,item);
    const task=tasks.get(m.task);
    const draft=m.kind==='receipt' && task?.state==='paused' && m.revision===task.revision;
    const attachment=lastAnswer.get(m.task)===m && (task?.state==='done' || draft) &&
      !task.pending && task.artifact ? task : null;
    const mark=!mine && state.messages[i-1]?.role!=='assistant';
    patch(item,[m,mark,question===m && choices,attachment,task?.target,!!task?.artifact],node=>{
      if (mine) {
        if (m.selection) node.append(el('span','',m.text),
          el('span','selection muted','已选 · '+choiceLabel(m.selection)));
        else node.textContent=m.text;
        return;
      }
      if (mark) node.append(el('span','mark'));
      const reading=m.role==='assistant' && !m.kind && !m.task && prose(m.text);
      node.append(reading || messageBody(m,state,openPanel));
      if(reading)node.append(button('查看原文',()=>{
        openPanel('回答原文').append(el('p','literal',m.text));
      },'','original'));
      if (m.kind==='choice') {
        if (question===m) node.append(work.askWhich());
        else if (m.candidates?.length) node.append(choiceHistory(m.candidates));
      }
      if (attachment) node.append(draft?work.draftLink(attachment):work.taskLine(attachment));
    });
  }
  // Never detach an unchanged article on append. It may contain a live selection.
  for (const [key,node] of articles) if (!next.has(key)) node.remove();
  let anchor=log.firstElementChild;
  for (const node of next.values()) {
    if (anchor===node) anchor=node.nextElementSibling;
    else log.insertBefore(node,anchor);
  }
  articles=next;
  restore();
}
let composing = false;
input.oncompositionstart = ()=>{composing=true};
input.oncompositionend = ()=>{composing=false};
input.oninput = ()=>{
  const choice=current?.draft.choice;
  current?.draft.edit(input.value);
  if(choice) work.render();
};
input.onkeydown = event=>{
  if (event.key==='Enter' && !event.shiftKey && !event.isComposing && !composing && event.keyCode!==229) {
    event.preventDefault();
    send();
  }
};
$('form').onsubmit = event=>{event.preventDefault();if (!composing) send()};
async function send(command) {
  if (!current || closing || composing || current.submitting || current.draft.conflict) return;
  if (!command && $('.send').disabled) return;
  if (command && (current.posted || running().length)) {
    notice(current,'请等当前回复结束，或先停止等待。');
    return;
  }
  const record = current;
  const d = record.draft;
  const edit = d.seq;
  // The shortcut has its own explicit target. Never send or clear an unfinished
  // message, its attachment, or its schedule when continuing a document.
  const choice = command ? null : JSON.stringify(grants.choices());
  const args = command ? {unified:true,...command} :
    {unified:true,text:d.text,...work.forSend(),...grants.choices()};
  record.submitting = true;
  updateInput();
  try {
    await d.flush();
    if ((!command && edit!==d.seq) || current!==record || closing) return;
    if (!command) args.version = d.markSubmitted();
    const request = record.uncertain && JSON.stringify(args)===JSON.stringify(record.uncertain.args)
      ? record.uncertain : unique('ask',record.id,args);
    record.posted = {id:request.id,seq:command?null:edit,choices:choice,selection:record.selection};
    updateInput();
    let received = false;
    await perform(request,()=>{received=true},record);
    if (!received && record.posted?.id===request.id) record.posted = null;
  } catch (error) {
    if (!d.error && !d.conflict) failure(error,record);
  } finally {
    record.submitting = false;
    if (record===current) updateInput();
  }
}
async function connect() {
  try {
    await api.connect();
    await refresh();
    let reading=false;
    polling ||= setInterval(async()=>{
      if (exited || reading || closing==='exiting') return;
      reading=true;
      try {await refresh(state?.cursor)} finally {reading=false}
    },600);
  } catch (error) {
    disconnected(error);
  }
}
input.focus({preventScroll:true});
connect();
