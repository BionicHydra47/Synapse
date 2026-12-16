import {el,button} from './view.js';

export const stem = name => name.replace(/\.(?:md|csv|txt)$/i,'');
const saved = new Map([
  ['等待明确继续。文件已保存，正文未独立核实','草稿已保存，先停在这里。'],
  ['已交付。文件已保存，正文未独立核实','新版已保存，正文请你审阅。'],
  ['已核对草稿中的数据行，等待明确继续','草稿已保存，已核对写入的数据行。'],
  ['已交付，逐项核对结果见记录','已保存。逐项核对结果可以在依据里查看。']
]);

// Only service-authored receipts may have a compact display. Plain messages,
// including unmarked history and model replies quoting a receipt, stay literal.
export function memorySummary(text) {
  const clean=text.replace(/，来源 [a-f0-9]{32}(?=。|\n|$)/g,'')
    .replace(/^output\/([^/\n]+) 请求 [a-f0-9]{32} 带入$/m,'$1 采用了以下约定')
    .replace(/(。影响 |、)output\/([^/\n]+?) (保留原件|等待重验)(?=、|$)/gm,'$1$2 $3');
  if (clean===text) return;
  const lines=clean.split('\n');
  const update=clean.match(/^已记住 (.+?)。影响 (.+)$/);
  if (update) return '记住了，'+update[1]+'。'+update[2].replaceAll(' 等待重验',' 需要重新核对')+'。';
  if (lines.every(line=>/^已记住 [^。]+$/.test(line))) {
    return '已记住'+(lines.length>1?'这些约定':'这条约定')+'。'+lines.map(line=>line.slice(4)).join('，')+'。';
  }
  return clean;
}
export function revisionSummary(task) {
  return task?.artifact ? '改动记下了，草稿还没动。' : '改动记下了，等你说继续。';
}
function shortText(message,state) {
  if (message.kind==='memory') return memorySummary(message.text);
  const task=(state.unified?.work || state.tasks).find(t=>t.id===message.task);
  if (message.kind==='revision' && message.text.includes('已记下改动，等待明确继续，原件未动')) {
    return revisionSummary(task);
  }
  if (message.kind==='receipt') {
    const start=task?.target+' 已回读核对。';
    if (message.text.startsWith(start)) {
      const summary=saved.get(message.text.slice(start.length));
      if (summary && !message.paused && message.revision===1) return summary.replace(/^新版/,'文稿');
      return summary || message.text.slice(start.length);
    }
    return message.text.replace(/^output\/[^/\n]+ 已回读核对。/,'');
  }
}
export function scheduleReceipt({text,due,until},openPanel) {
  // Keep the exact original window available even after a stop or reschedule.
  const times=[due,until];
  if(!times.every(t=>typeof t==='string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(t) && Number.isFinite(Date.parse(t))))return;
  const [start,end]=times.map(t=>new Date(t).toLocaleString('zh-CN',{hour12:false}));
  const group=document.createDocumentFragment();
  group.append(el('p','literal','已登记排期（本机时间）\n开始 '+start+'\n截止 '+end),
    button('排期详情',()=>{
      const panel=openPanel('排期详情');
      panel.append(el('p','muted','登记时的原文'),el('p','literal',text));
      if(!text.includes(due))panel.append(el('p','literal','开始 '+due));
      panel.append(el('p','literal','截止 '+until));
    },'','original'));
  return group;
}
export function messageBody(message,state,openPanel) {
  if(message.kind==='schedule')return scheduleReceipt(message,openPanel) || el('p','literal',message.text);
  return el('p','literal',shortText(message,state) || message.text);
}

export function choiceLabel({document,material}) {
  return [material,document].filter(Boolean).join(' · ');
}
export function choiceHistory(candidates) {
  const list=el('ol','choice-history muted');
  for(const entry of candidates) list.append(el('li','literal',choiceLabel(entry)));
  return list;
}

// A write with matching bytes and a successful receipt ties the displayed
// artifact to a specific revision. Avoid inferring content accuracy from it.
export function changeStatus(task,events) {
  const last=task.changes?.at(-1);
  const write=events.findLast(e=>e.kind==='write' && ['verified','reconciled'].includes(e.result) &&
    e.sha256===task.artifact);
  if (task.pending || !write) return {label:'改口记录 · 待核',tone:'attention'};
  if (write.revision<last.revision) return {label:'待应用 · 原稿未动',tone:'attention'};
  if (task.validation==='conflict') return {label:'已写入 · 核对有冲突',tone:'attention'};
  return {label:'改口后已保存新版',tone:'accent'};
}
export function editRange(old,line) {
  if(!old || old===line)return;
  const before=Array.from(old),after=Array.from(line);
  let left=0,right=0;
  while(left<before.length && before[left]===after[left])left++;
  while(right<Math.min(before.length,after.length)-left && before.at(-1-right)===after.at(-1-right))right++;
  const end=after.length-right;
  if(!left && !right || end===left || end-left>80)return;
  // Compare whole characters, then locate them in the original JS string.
  return {start:after.slice(0,left).join('').length,end:after.slice(0,end).join('').length};
}
export function appendText(node,text,edit,offset=0) {
  if(!text)return;
  if(!edit || edit.end<=offset || edit.start>=offset+text.length) {
    node.append(text);
    return;
  }
  const start=Math.max(0,edit.start-offset),end=edit.end-offset;
  node.append(text.slice(0,start),el('mark','',text.slice(start,end)),text.slice(end));
}
export function lineStyle(line,index) {
  if(/^(?:待办|下一步|注意事项|安排)[：:]?$/.test(line.trim()))return 'subhead';
  if(index===0 && /^(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日$/.test(line.trim()))return 'date';
  return '';
}
export function manuscript(text,previous) {
  const paper=el('div','manuscript literal');
  // Margins and rulers separate sections without parsing markup or changing text.
  const lines=text.split('\n');
  const prior=previous?.split('\n');
  const short=text.length<=38 && lines.length<=2;
  if(short)paper.classList.add('short');
  lines.forEach((line,index)=>{
    if (index) paper.append('\n');
    const span=el('span',lineStyle(line,index));
    if(short) {
      // Keep only brief clauses together. For longer ones keep-all can orphan punctuation.
      const clauses=line.split(/(?<=[，；。！？])/);
      if(clauses.length>1 && clauses.every(part=>part.length<=9))span.classList.add('clauses');
    }
    appendText(span,line,editRange(prior?.[index],line));
    paper.append(span);
  });
  return paper;
}
