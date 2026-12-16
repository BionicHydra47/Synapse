import {el} from './view.js';
import {appendText,editRange,lineStyle} from './receipts.js';

function inline(node,line,edit,offset=0) {
  let start=0;
  for(const match of line.matchAll(/`([^`]+)`|\*\*([^*`]+)\*\*/g)) {
    const prefix=line.slice(start,match.index);
    if(/[`*]/.test(prefix))return false;
    appendText(node,prefix,edit,offset+start);
    start=match.index+match[0].length;
    if(match[2]) {
      // An exponent like 2**3**2 must never turn into 232.
      if(/[\w)\]]$/.test(prefix) || /[\w(\[]/.test(line[start]||'') || match[2].trim()!==match[2])return false;
    }
    const item=el(match[1]?'code':'strong');
    appendText(item,match[1]||match[2],edit,offset+match.index+(match[1]?1:2));
    node.append(item);
  }
  const tail=line.slice(start);
  if(/[`*]/.test(tail))return false;
  appendText(node,tail,edit,offset+start);
  return true;
}

// Only present a complete, unambiguous outline. Returning nothing keeps the
// existing literal display for short replies, mixed syntax and partial text.
export function prose(text,previous) {
  if(text.length>16384 || !/^#{1,3} \S/m.test(text) || /\r(?!\n)/.test(text))return;
  const lines=text.split('\n');
  if(lines.length>256)return;
  const body=el('div','prose');
  const prior=previous!==text && previous?.split('\n');
  let list;
  for(let i=0;i<lines.length;i++) {
    const line=lines[i].replace(/\r$/,'');
    if(!line.trim()) {list=null;continue}
    if(/^```[\w+#-]*$/.test(line)) {
      const first=++i;
      while(i<lines.length && !/^```\r?$/.test(lines[i]))i++;
      if(i===lines.length || i===first)return;
      const block=el('pre');
      for(let j=first;j<i;j++)appendText(block,lines[j]+'\n',editRange(prior?.[j],lines[j]));
      body.append(block);
      list=null;
      continue;
    }
    if(/^(?:\s|~{3}|#(?!#{0,2} \S))|[\\|<>$^\[\]]/.test(line))return;
    const edit=editRange(prior?.[i]?.replace(/\r$/,''),line);
    const entry=line.match(/^(-|[1-9]\d?\.) (\S.*)$/);
    if(entry) {
      const tag=entry[1]==='-'?'ul':'ol';
      if(list?.localName!==tag)body.append(list=el(tag));
      const item=el('li');
      if(tag==='ol')item.value=parseInt(entry[1],10);
      if(!inline(item,entry[2],edit,entry[1].length+1))return;
      list.append(item);
      continue;
    }
    if(/^(?:[-=_]{3,}|(?:[-+]|\d+[.)])(?:\s|$))/.test(line))return;
    list=null;
    const title=line.match(/^(#{1,3}) (\S.*)$/);
    const node=title?el('h'+(title[1].length+1)):el('p',lineStyle(line,i));
    if(!inline(node,title?title[2]:line,edit,title?title[1].length+1:0))return;
    body.append(node);
  }
  if(body.querySelector('h2,h3,h4') && body.querySelector('li,strong,pre'))return body;
}
