import {$,button,el,row,patch} from './view.js';
import {attachMenu} from './menu.js';
import {localTime} from './work.js';
import {memorySummary} from './receipts.js';

const modes={share:'允许发送已获准的约定',local:'仅在本机使用',off:'关闭取用'};
export function field(title,input) {
  const label=el('label','field',title);
  label.append(input);
  return label;
}
export function check(title) {
  const label=el('label','check');
  const box=el('input');
  box.type='checkbox';
  label.append(box,title);
  return label;
}
export function limits(panel,budget) {
  if (!budget) {
    panel.append(el('p','muted','尚未批准请求。发送消息后，先核对范围和本机上限。'));
    return;
  }
  const count=el('span','',String(budget.requests));
  const summary=el('p','budget');
  summary.append(count,' 次模型请求 · '+budget.tools+' 次文件操作');
  panel.append(summary,
    el('p','muted','截止 '+localTime(budget.expires)+' · 所有工作共用'));
  if (!budget.requests || !budget.tools || budget.expires*1000<Date.now()) {
    panel.append(el('p','attention','额度用尽或到期。重新说明要求，或在原工作上点“继续”，核对新上限后再批准。'));
  }
  return count;
}
export function controls(ctx,work) {
  const {openPanel,act,close}=ctx;
  function account() {
    const {account,budget,usage,mode}=ctx.state;
    const panel=openPanel('连接与用量');
    panel.append(el('p','',account.message));
    if (!account.authorized && !account.renewable) {
      if (mode!=='simulation') panel.append(el('p','muted','将在系统浏览器中打开官方授权页。请本人登录，并核实 ChatGPT 用量设置中应用点数已关闭。'));
      panel.append(row(button('开始连接',()=>{
        close();
        act('login',{confirm:true});
      },'link','primary')));
    }
    if (mode==='direct' && (account.authorized || account.renewable) && !account.creditsOff) {
      const verified=check('我已在 ChatGPT 用量设置核实应用点数已关闭');
      const save=button('记录点数确认',()=>{
        if (verified.querySelector('input').checked) {
          close();
          act('creditsOff',{confirm:true});
        }
      },'','primary');
      save.disabled=true;
      verified.onchange=()=>{save.disabled=!verified.querySelector('input').checked};
      panel.append(verified,row(save));
    }
    panel.append(el('h3','','本机剩余上限'),el('p','muted','此处显示本地控制次数，套餐余额请在 ChatGPT 中核实。'));
    limits(panel,budget);
    panel.append(el('h3','','当前对话用量'),el('p','','已尝试请求 '+(usage?.requests??'未知')+' 次'+(usage?.total_tokens!=null?' · 共 '+usage.total_tokens+' 个词元':'')),
      el('p','muted','应用实际扣量 '+(usage?.application??'未核实')+'。已发出的请求即使取消也可能计入用量。'));
    if (account.loggedIn) panel.append(row(button('断开账号',()=>{
      const next=openPanel('断开本机连接？');
      next.append(el('p','','暂停后台派发并停止专用后台。保留本机草稿、工作和成果。重新使用套餐需要再次连接。'),
        row(button('确认断开',()=>{close();act('disconnect')},'link','primary')));
    })));
  }
  function backgroundSummary(panel) {
    const worker=ctx.state.worker;
    const active=worker.alive && !worker.held;
    panel.append(el('p','accent',worker.held?'后台已暂停派发':worker.alive?'专用后台运行中':'专用后台未运行'));
    panel.append(el('p','',active?'关窗会保存草稿。电脑保持运行、许可有效时，已批准的后台工作仍可在时限内执行。':
      '关窗会保存草稿。当前没有可接新工作的后台。'));
    panel.append(el('p','muted','错过截止时间不会补做。暂停派发不撤回已发送的请求，在“工作与成果”中可暂停或终止单件工作。'));
    for (const entry of worker.pending || []) {
      const item=el('section','record');
      item.append(el('p','literal',entry.goal),el('p','muted',
        (entry.state==='paused'?'已暂停':'排期')+' · '+localTime(entry.due)+' 到 '+localTime(entry.until)));
      const task=work.list().find(t=>t.id===entry.task && t.thread===entry.thread);
      if (task) item.append(button('查看这件工作',()=>work.history(task),'open'));
      panel.append(item);
    }
  }
  function background() {
    const panel=openPanel('后台与关窗');
    const held=ctx.state.worker.held;
    backgroundSummary(panel);
    panel.append(row(button(held?'恢复后台派发':'暂停后台派发',()=>{
      close();act(held?'release':'hold');
    },held?'play':'pause','primary'),button('彻底退出',quit,'exit')));
  }
  function quit() {
    const panel=openPanel('彻底退出 Synapse？');
    panel.append(el('p','','保存草稿并停止专用后台。尚未领取的排期将暂停，需要明确继续。保留账号连接与本机资料。'));
    backgroundSummary(panel);
    const exit=button('确认退出',async()=>{
      exit.disabled=true;
      await ctx.exit();
      exit.disabled=false;
    },'exit','primary');
    panel.append(row(exit,button('返回',close)));
  }
  async function remember(args) {
    const result=await act('memory',args,()=>{});
    if (result) memories(result.text);
  }
  function edit(item) {
    const panel=openPanel(item?'纠正这条约定':'新增约定');
    const purpose=el('input');
    purpose.value=item?.purpose || '';
    purpose.placeholder='例如 便笺';
    purpose.readOnly=!!item;
    const text=el('textarea');
    text.value=item?.text || '';
    text.rows=3;
    const local=check('这条仅留在本机');
    const option=local.querySelector('input');
    option.checked=item?.shared===false || ctx.state.memoryMode!=='share';
    option.disabled=option.checked;
    panel.append(field('用途',purpose),field('约定内容',text),local,
      el('p','muted','同一用途的相关工作可能暂停等候重验。过去的成品保留。'));
    const save=button('保存约定',async()=>{
      if (!purpose.value.trim() || !text.value.trim()) {
        $('#problem').textContent='请填写用途和约定内容。';
        return;
      }
      const args={action:item?'change':'add',text:text.value,purpose:purpose.value.trim()};
      if (item) args.memory=item.id;
      if (option.checked) args.mode='local';
      save.disabled=true;
      await remember(args);
      save.disabled=false;
    },'','primary');
    panel.append(row(save,button('返回',()=>memories())));
    (item?text:purpose).focus();
  }
  async function remove(action,item) {
    const label={delete:'删除原文',disable:'停用',withdraw:'撤回'}[action];
    const args={action,memory:item.id};
    const panel=openPanel(label+'这条约定？');
    panel.append(el('p','literal',item.text));
    let text='相关工作可能暂停等候重验，原有记录和成品保留。';
    if (action==='delete') {
      const result=await act('memory',args,()=>{});
      if (!result) return;
      text=result.text;
      args.confirm=true;
    }
    panel.append(el('p','muted',text),row(button('确认'+label,()=>remember(args),'','primary'),
      button('返回',()=>memories())));
  }
  function affectedWork(impact) {
    const {state}=ctx;
    const locate=()=>work.list().find(t=>t.id===impact.task && t.target===impact.target &&
      (t.thread || state.thread)===(impact.thread || state.thread));
    const original=locate();
    if (!original) return el('p','muted','原工作暂不可查看。');
    const name=original.target.split('/').at(-1);
    const label=original.artifact?'查看成果':'查看依据';
    return button(name+' · '+label,()=>{
      const task=locate();
      if (!task || task.revision!==original.revision || task.artifact!==original.artifact) {
        $('#problem').textContent='原工作已变化，请重新查看约定。';
        return;
      }
      if (task.artifact) work.openFile(task);
      else work.history(task);
    },'open','impact accent');
  }
  function memories(note) {
    const panel=openPanel('约定');
    panel.append(el('p','muted','约定按工作区和用途生效，适用于各个项目中的同类工作。'));
    const {memoryMode,memories:items}=ctx.state;
    if (note) panel.append(el('p','accent literal',memorySummary(note,ctx.state) || note));
    const mode=el('select');
    for (const [value,title] of Object.entries(modes)) mode.add(new Option(title,value));
    mode.value=memoryMode;
    const change=button('应用',()=>remember({action:'mode',mode:mode.value}));
    change.disabled=true;
    mode.onchange=()=>{change.disabled=mode.value===memoryMode};
    panel.append(row(field('约定的使用范围',mode),change),el('p','muted','调整后，相关工作可能暂停。本机约定不会自动共享。'));
    if (memoryMode!=='off') panel.append(row(button('新增约定',()=>edit(),'new','primary')));
    if (!items.length) panel.append(el('p','muted','暂无约定。'));
    for (const item of [...items].reverse()) {
      const part=el('section','record');
      part.append(el('p','muted',(item.purpose || '未标用途')+' · '+(item.active?(item.shared?'允许取用':'仅本机'):'历史')),
        el('p','literal',item.text));
      if (item.quote && item.quote!==item.text) part.append(el('p','muted literal','来自「'+item.quote+'」'));
      if (item.impacts?.length) {
        part.append(el('p','muted','受影响的工作'));
        for (const impact of item.impacts) part.append(affectedWork(impact));
      }
      const actions=row();
      if (item.active && memoryMode!=='off') actions.append(button('纠正',()=>edit(item)),
        button('停用',()=>remove('disable',item)),button('撤回',()=>remove('withdraw',item)));
      actions.append(button('删除原文',()=>remove('delete',item)));
      part.append(actions);
      panel.append(part);
    }
  }
  function pendingInputs() {
    return ctx.state.jobs.filter(job=>job.review && job.state!=='running');
  }
  async function review() {
    const panel=openPanel('待核对的原话');
    panel.append(el('p','muted','这些话可能已经送达。请先核对对话和成果。'));
    const entries=el('div','','正在读取…');
    panel.append(entries);
    try {
      const texts=ctx.state.unified?.reviewCount
        ? (await api.action({op:'reviews',thread:ctx.current.id})).texts
        : pendingInputs().reverse().map(job=>job.review);
      entries.textContent=texts.length?'':'没有待核对的原话。';
      for(const text of texts)entries.append(el('p','record literal',text));
    } catch(error) {entries.textContent=error.message}
  }
  function find() {
    const panel=openPanel('查找原话');
    const search=el('input');
    search.type='search';
    search.setAttribute('aria-label','查找原话');
    search.placeholder='输入关键词，在本机查找';
    const results=el('div');
    const form=el('form','row search');
    const submit=button('查找',()=>{},'find','primary');
    submit.type='submit';
    let version=0;
    form.onsubmit=async event=>{
      event.preventDefault();
      const text=search.value.trim();
      if (!text) {search.focus();return}
      const request=++version;
      results.textContent='正在查找…';
      try {
        const {matches}=await api.action({op:'lookup',thread:ctx.current.id,args:{text}});
        if (request!==version) return;
        results.textContent=matches.length?'':'没有找到匹配的原话。';
        for (const match of matches) {
          const part=el('section','record');
          const speaker=match.review?'我 · 待核对':match.role==='user'?'我':'Synapse';
          part.append(el('p','muted',speaker),el('p','literal',match.text));
          results.append(part);
        }
      } catch (error) {
        if (request===version) results.textContent=error.message;
      }
    };
    search.onkeydown=event=>{
      if (event.key==='Escape' && !event.isComposing) {event.preventDefault();close()}
    };
    search.oninput=()=>{version++;results.replaceChildren()};
    form.append(search,submit);
    panel.append(form,results);
    if (ctx.state.unified?.reviewCount || pendingInputs().length) {
      panel.append(row(button('查看待核原话',review,'history')));
    }
    search.focus();
  }
  function drafts() {
    const panel=openPanel('未发草稿');
    for (const item of ctx.state.unified.drafts) {
      panel.append(button(item.preview,async()=>{
        const view=openPanel('未发草稿');
        view.textContent='正在读取…';
        try {
          const {thread,draft}=await api.action({op:'state',thread:item.thread});
          if (thread!==item.thread || draft.version!==item.version) {
            view.replaceChildren(el('p','attention','草稿已变化，请重新打开。'));
            return;
          }
          const target=ctx.current.draft;
          const append=button(target.text?'追加到输入框':'放入输入框',()=>{
            close();
            target.edit(target.text ? target.text+'\n'+draft.text : draft.text);
            $('.compose textarea').focus();
          },'new','primary');
          view.replaceChildren(el('p','literal',draft.text),row(append));
        } catch(error) {view.textContent=error.message}
      },'paper','excerpt'));
    }
  }
  function theme(value) {
    document.documentElement.dataset.theme=value;
    sessionStorage.setItem('appearance',value);
  }
  attachMenu([
    ['连接与用量',account,'link'],['后台与关窗',background,'clock'],
    ['外观',null,'sun'],['彻底退出',quit,'exit']
  ],theme);
  $('#find').onclick=find;
  $('#rules').onclick=()=>memories();
  $('#drafts').onclick=drafts;
  $('#account').onclick=account;
  document.addEventListener('keydown',event=>{
    if(event.ctrlKey && event.key.toLowerCase()==='k' && !event.isComposing && ctx.current &&
        !$('dialog').open && !$('main').inert) {
      event.preventDefault();
      find();
    }
  });
  function render() {
    $('#find').disabled=$('#rules').disabled=false;
    $('#drafts').hidden=!ctx.state.unified?.drafts?.length;
    $('#more').disabled=$('#account').disabled=false;
    const {worker,account,budget}=ctx.state;
    $('#account').classList.toggle('invite',!account.authorized);
    $('#account').setAttribute('aria-label',$('#account span').textContent);
    const bar=$('#background');
    patch(bar,[worker.alive,worker.held,worker.pending,budget?.requests,budget?.tools],box=>{
      if (worker.alive || worker.pending?.length) box.append(button(worker.held?'后台已暂停':
        worker.alive?'关窗后后台仍可运行':'有排期 · 后台未运行',background,'clock'));
      if (budget && (!budget.requests || !budget.tools)) box.append(button('本机额度用尽',()=>$('#account').click()));
    });
  }
  return {render,account,background,review};
}
