// Remember the visible line, not a percentage of the conversation. An open
// sheet or a different width may have changed every line above it.
function firstVisible(nodes,edge) {
  let start=0,end=nodes.length;
  while(start<end) {
    const mid=(start+end)>>1;
    if(nodes[mid].getBoundingClientRect().bottom<edge)start=mid+1;
    else end=mid;
  }
  return start;
}
function letter(text,offset) {
  const range=document.createRange();
  range.setStart(text,offset);
  range.setEnd(text,offset+1);
  return range.getBoundingClientRect();
}
// A reloaded paper can have new text nodes, especially around a marked edit.
// Store a paragraph number and character offset, without retaining its DOM.
const parts=block=>block.querySelectorAll('.prose :is(h2,h3,h4,p,li,pre),.manuscript.literal>span');
const plain=block=>(block.matches('p,span')?block:block.querySelector('p'))?.firstChild;
function point(section,visible) {
  const walker=document.createTreeWalker(section,NodeFilter.SHOW_TEXT);
  let offset=0;
  while(walker.nextNode()) {
    const text=walker.currentNode;
    if(text.length && visible(text,offset))return {text,offset};
    offset+=text.length;
  }
}
export function bookmark(container) {
  const edge=container.getBoundingClientRect().top;
  const index=firstVisible(container.children,edge+2);
  const block=container.children[index];
  if(!block)return;
  const bounds=block.getBoundingClientRect();
  const top={index,offset:bounds.top-edge};
  if(bounds.top>=edge-2)return top;
  const lines=parts(block);
  const line=firstVisible(lines,edge+2);
  const found=lines[line] && point(lines[line],text=>letter(text,text.length-1).bottom>=edge+2);
  const text=found?.text || plain(block);
  if(text?.nodeType!==Node.TEXT_NODE || !text.length)return top;
  let start=0,end=text.length-1;
  while(start<end) {
    const mid=(start+end)>>1;
    if(letter(text,mid).bottom<edge+2)start=mid+1;
    else end=mid;
  }
  return {index,line,character:start+(found?.offset||0),offset:letter(text,start).top-edge};
}
export function returnTo(container,position) {
  if(!position)return;
  const block=container.children[position.index];
  if(!block)return;
  const line=position.line!=null && parts(block)[position.line];
  const found=line && point(line,(text,offset)=>offset+text.length>position.character);
  const text=found?.text || plain(block);
  const character=position.character-(found?.offset||0);
  const bounds=character<text?.length?letter(text,character):block.getBoundingClientRect();
  const shift=bounds.top-container.getBoundingClientRect().top-position.offset;
  if(Math.abs(shift)>=.7)container.scrollTop+=shift;
}

export function conversation(log) {
  let following=true, position, width, height, previousEnd;
  function reachedEnd() {
    return log.scrollTop>=previousEnd-1;
  }
  function atBottom() {
    if(log.clientWidth!==width || log.clientHeight!==height)return following || reachedEnd();
    previousEnd=log.scrollHeight-log.clientHeight;
    const end=previousEnd-log.scrollTop<16;
    // A keystroke can arrive before the preceding scroll event is delivered.
    if(following && !end) {
      following=false;
      position=bookmark(log);
    }
    return end;
  }
  function followLog() {
    following=true;
    log.scrollTop=log.scrollHeight;
  }
  function restore() {
    if(!log.clientHeight)return;
    if(following)followLog();
    else returnTo(log,position);
  }
  log.addEventListener('scroll',()=>{
    // Browsers clamp scrollTop during a resize. Restore the previous line
    // before accepting that synthetic scroll as a new reading position.
    if(log.clientWidth!==width || log.clientHeight!==height)return;
    following=atBottom();
    if(!following)position=bookmark(log);
  });
  new ResizeObserver(()=>{
    // Scrolling to the end and resizing can share a frame. The scroll event
    // then sees the new dimensions but the offset can still be the old end.
    if(reachedEnd())following=true;
    width=log.clientWidth;
    height=log.clientHeight;
    restore();
    previousEnd=log.scrollHeight-height;
  }).observe(log);
  return {atBottom,followLog,restore};
}

export function resizeSheet(panel) {
  const handle=panel.querySelector('[role=separator]');
  let drag;
  function size(value) {
    const max=Math.max(298,Math.min(innerWidth*.5,innerWidth-606));
    if(value!=null)panel.style.setProperty('--reader-width',Math.round(Math.min(max,Math.max(298,value)))+'px');
    handle.setAttribute('aria-valuemax',String(Math.floor(max)));
    handle.setAttribute('aria-valuenow',String(panel.offsetWidth));
  }
  new ResizeObserver(()=>{if(panel.offsetWidth)size()}).observe(panel);
  handle.onpointerdown=event=>{
    if(event.button!==0)return;
    handle.setPointerCapture(event.pointerId);
    drag={x:event.clientX,width:panel.offsetWidth,id:event.pointerId};
  };
  handle.onpointermove=event=>{
    if(drag?.id===event.pointerId)size(drag.width+drag.x-event.clientX);
  };
  handle.onlostpointercapture=()=>{drag=null};
  handle.ondblclick=()=>panel.style.removeProperty('--reader-width');
  handle.onkeydown=event=>{
    const increment=event.shiftKey?48:16;
    switch(event.key) {
      case 'ArrowLeft': size(panel.offsetWidth+increment);break;
      case 'ArrowRight': size(panel.offsetWidth-increment);break;
      case 'Home': size(298);break;
      case 'End': size(innerWidth);break;
      case 'Enter': panel.style.removeProperty('--reader-width');break;
      default:return;
    }
    event.preventDefault();
  };
}
