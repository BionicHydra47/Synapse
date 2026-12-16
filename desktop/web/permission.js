import {$,button,el,row,patch} from './view.js';
import {localTime} from './work.js';
import {field,check,limits} from './controls.js';

const isoLocal = value=>{
  const date=new Date(value);
  return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16);
};
const key = record=>'choices-'+record.id;
export function permissions(ctx,options) {
  const {openPanel,close,act}=ctx;
  const input=$('textarea');
  function choices() {
    return ctx.current.choices ||= JSON.parse(sessionStorage.getItem(key(ctx.current)) || '{}');
  }
  function setChoices(values) {
    Object.assign(choices(),values);
    sessionStorage.setItem(key(ctx.current),JSON.stringify(choices()));
    render();
    close();
    input.focus();
  }
  function materials() {
    const panel=openPanel('添加材料');
    const file=el('input');
    file.type='file';
    file.accept='.txt,.md,.csv';
    const preview=el('div');
    const existing=el('div','materials');
    const name=el('input');
    name.value='粘贴材料.txt';
    const text=el('textarea');
    text.rows=4;
    text.placeholder='在这里粘贴材料正文';
    const paste=el('details');
    paste.append(el('summary','','粘贴一份材料'),field('名称',name),field('材料正文',text));
    panel.append(el('p','muted','先在本机保存副本。发送前会请你核对范围。'),
      field('UTF-8 文本、Markdown 或 CSV，最多 64 KiB',file),preview,paste,existing);
    const attach=async (filename,content,control)=>{
      if (!content.trim() || new TextEncoder().encode(content).length>65536 || content.includes('\0')) {
        $('#problem').textContent='请选择非空的普通文本，最多 64 KiB。';
        return;
      }
      control.disabled=true;
      const result=await act('import',{name:filename,text:content},()=>{});
      control.disabled=false;
      if (result) setChoices({material:result.id});
    };
    const save=button('附上粘贴内容',()=>attach(name.value,text.value,save),'clip','primary');
    paste.append(save);
    file.onchange=async()=>{
      preview.replaceChildren();
      $('#problem').textContent='';
      const item=file.files[0];
      if (!item) return;
      if (item.size>65536 || !/\.(txt|md|csv)$/i.test(item.name)) {
        $('#problem').textContent='仅支持 64 KiB 内的 .txt、.md、.csv。';
        return;
      }
      try {
        const body=new TextDecoder('utf-8',{fatal:true}).decode(await item.arrayBuffer());
        if (!file.isConnected || file.files[0]!==item) return;
        const accept=button('保存并附上',()=>attach(item.name,body,accept),'clip','primary');
        preview.append(el('p','muted',item.name),el('p','literal sample',body),row(accept));
      } catch {
        if (file.isConnected) $('#problem').textContent='无法解码。请另存为 UTF-8 文本再选择。';
      }
    };
    if (ctx.state.materials.length) existing.append(el('h3','','已保存的材料'));
    for (const item of ctx.state.materials) {
      const pick=button('',async()=>{
        const body=openPanel(item.name);
        body.textContent='正在读取…';
        try {
          const file=await api.action({op:'material',thread:ctx.current.id,args:{material:item.id}});
          if (file.id!==item.id || file.name!==item.name) {
            body.textContent='材料已变化，请重新选取。';
            return;
          }
          body.replaceChildren(el('p','literal',file.text),row(
            button('附上这份材料',()=>setChoices({material:item.id}),'clip','primary'),
            button('返回',materials)));
        } catch(error) {
          body.replaceChildren(el('p','attention',error.message),button('返回',materials));
        }
      },'paper');
      pick.append(el('span','',item.name+' · '+item.size+' 字节'));
      existing.append(pick);
    }
  }
  function timing() {
    const panel=openPanel('安排一次后台工作');
    panel.append(el('p','muted','按本机时区填写。发送委托后还需确认范围和上限，超时不补做。'));
    const due=el('input'),until=el('input');
    due.type=until.type='datetime-local';
    if (choices().due) {
      due.value=isoLocal(choices().due);
      until.value=isoLocal(choices().until);
    }
    due.onchange=()=>{
      if (due.value && !until.value) until.value=isoLocal(Date.parse(due.value)+3600000);
    };
    const apply=button('附上时间',()=>{
      if (!(Date.now()<Date.parse(due.value) && Date.parse(due.value)<Date.parse(until.value))) {
        $('#problem').textContent='请选择将来的开始时间，再填一个更晚的截止时间。';
        return;
      }
      setChoices({due:new Date(due.value).toISOString(),until:new Date(until.value).toISOString()});
    },'clock','primary');
    panel.append(field('开始时间',due),field('截止时间',until),row(apply));
  }
  function proposal(p) {
    const scheduled=p.kind==='schedule';
    const panel=openPanel(scheduled?'核对单次排期':'核对这次授权');
    const {account,mode,messages,memories}=ctx.state;
    const scope=p.scope;
    const display=p.display || {};
    const instruction=display.instruction || messages.findLast(m=>m.role==='user')?.text;
    for (const edit of display.preceding || []) panel.append(el('p','literal sample',edit));
    if (instruction) panel.append(el('p','literal sample',instruction));
    if (scheduled) panel.append(el('p','accent',localTime(p.due)+' 至 '+localTime(p.until)),
      el('p','muted','本机时间。保持开机时，关窗后仍可执行一次，超时不补做。'));
    if (display.scheduleChange==='replace') panel.append(el('p','attention','批准后将替代原排期。'));
    if (display.scheduleChange==='cancel') panel.append(el('p','attention','更换材料会取消原排期。'));
    if (display.connectionChanged) panel.append(el('p','attention','换了连接，需重新授权，不附带过去的对话。'));
    if (display.affected?.length) panel.append(el('p','attention','原排期将失效，涉及 '+display.affected.join('、')));
    const list=el('dl','scope');
    const include=(term,value)=>{
      if (value) list.append(el('dt','',term),el('dd','literal',value));
    };
    if (display.task) {
      include('原要求',display.task.goal);
      include('已改为',display.task.changes?.map(c=>c.source).join('\n'));
    }
    include('对话','本机留存，发送这次要求给模型');
    const preview=scope.preview || messages;
    const context=(scope.messages || []).map(id=>preview.find(m=>m.id===id)?.text);
    const rules=(scope.sources || []).map(id=>memories.find(m=>m.id===id)?.text);
    const material=scope.material;
    const readable=path=>material && (path===material.path || path.split('/').at(-1).split('.')[0]===material.id);
    const files=[...(scope.read || []),...(scope.share || [])];
    if (!files.every(readable) || rules.some(v=>!v) || context.some(v=>!v)) {
      panel.append(el('p','attention','材料、约定或前文暂时无法核对，请重新打开。'));
      return;
    }
    if (material) include(scope.share?.length?'读取并发送':'读取',material.name);
    const target=display.target || scope.write?.[0]?.split('/').at(-1);
    if (target) include('写入并回读',target);
    if (display.readsDraft || scope.draft) include('续写','授权期内，可读取并发送这份文件上次保存且版本匹配的原稿。');
    if (scope.memory) {
      const mode={share:'只发送同用途且获准的内容',local:'仅在本机使用',off:'不取用'};
      include(scope.purpose ? scope.purpose+'约定' : '约定',[mode[scope.memory],...rules].filter(Boolean).join('\n'));
    }
    panel.append(list);
    if (context.length) {
      const recent=el('details');
      recent.append(el('summary','','将附带 '+context.length+' 条前文'));
      for (const text of context) recent.append(el('p','literal',text));
      panel.append(recent);
    }
    if (display.limitsChanged) {
      const names={requests:'请求次数',tools:'文件操作次数',expires:'有效期'};
      const changed=display.limitsChanged.map(k=>names[k]);
      if (!changed.length) panel.append(el('p','muted','沿用剩余额度和截止时间。'));
      else if (ctx.state.budget) panel.append(el('p','attention','本次会调整'+changed.join('、')+'。'));
    }
    const count=limits(panel,p.limits);
    if (account.renewable) panel.append(el('p','attention',account.message));
    else if (!account.authorized) {
      panel.append(el('p','attention',account.message),row(button('连接 ChatGPT',options.account,'link','primary')));
      return;
    }
    const cap=el('input');
    cap.type='number';
    cap.required=true;
    cap.min='1';
    cap.max=cap.value=String(p.limits.requests);
    const adjust=el('div','row cap');
    adjust.append(field('模型请求上限',cap),el('span','muted','可调至 1–'+cap.max+' 次'));
    panel.append(adjust);
    const confirm=button(scheduled?'批准单次排期':'批准并继续',()=>{
      if (ctx.state.proposal?.id!==p.id) {
        $('#problem').textContent='委托已变化，请返回核对最新范围。';
        return;
      }
      if (!cap.reportValidity()) return;
      const args={proposal:p.id,confirm:true};
      if (cap.valueAsNumber!==p.limits.requests) args.requests=cap.valueAsNumber;
      if (mode==='direct') {
        if (!credits.querySelector('input').checked) return;
        args.creditsOff=true;
      }
      close();
      act(p.kind,args);
    },scheduled?'clock':'play','primary');
    const credits=check('我已在 ChatGPT 用量设置中核实，应用点数已关闭');
    const validate=()=>{
      count.textContent=cap.validity.valid?String(cap.valueAsNumber):'—';
      confirm.disabled=!cap.validity.valid || (mode==='direct' && !credits.querySelector('input').checked);
    };
    cap.oninput=credits.onchange=validate;
    validate();
    if (mode==='direct') panel.append(credits);
    else panel.append(el('p','muted','模拟服务，不连接真实账号。'));
    const revise=button('返回修改',()=>{
      close();
      input.focus();
      if (!input.value && instruction) {
        ctx.current.draft.edit(instruction);
        setChoices({due:p.due,until:p.until,material:scope.material?.id});
      }
    });
    panel.append(row(confirm,revise));
  }
  function render() {
    $('#attach').disabled=$('#timing').disabled=false;
    const {state,current}=ctx;
    const pending=state.proposal;
    const busy=state.jobs.some(j=>j.state==='running' && ['grant','schedule'].includes(j.op));
    patch($('#proposal'),[pending,busy],box=>{
      if (!pending || busy) return;
      const scheduled=pending.kind==='schedule';
      box.append(button(scheduled?'核对定时':'核对授权',()=>proposal(pending),scheduled?'clock':'link','primary'),
        el('span','muted',scheduled?localTime(pending.due):'等待你确认后发送'));
    });
    const selection=choices();
    patch($('#choices'),[current.id,selection,state.materials],box=>{
      if (selection.material) {
        const item=state.materials.find(f=>f.id===selection.material);
        const label=button('',materials,'clip','file');
        label.append(el('span','truncate',item?.name || '请重新选择材料'));
        label.title=item?.name || '请重新选择材料';
        box.append(row(label,button('移除材料',()=>setChoices({material:undefined}),'close','icon')));
      }
      if (selection.due) box.append(row(button(localTime(selection.due),timing,'clock'),
        button('移除定时',()=>setChoices({due:undefined,until:undefined}),'close','icon')));
    });
  }
  function accepted(job) {
    const record=ctx.current;
    if (job?.state==='done' && record.posted?.choices===JSON.stringify(choices())) {
      record.choices={};
      sessionStorage.removeItem(key(record));
    }
  }
  $('#attach').onclick=materials;
  $('#timing').onclick=timing;
  return {render,choices,accepted};
}
