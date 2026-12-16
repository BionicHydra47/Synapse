export const $ = selector => document.querySelector(selector);
export function el(tag, cls='', text='') {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.textContent = text;
  return node;
}
export function details(title,...lines) {
  const block = el('details');
  block.append(el('summary','',title));
  for (const line of lines) block.append(el('p','literal muted',line));
  return block;
}
export function glyph(id) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', 'icons.svg#' + id);
  svg.setAttribute('aria-hidden','true');
  svg.append(use);
  return svg;
}
export function button(label, action, icon='', cls='') {
  const node = el('button', cls);
  node.type = 'button';
  if (icon) node.append(glyph(icon));
  if (cls.split(' ').includes('icon')) {
    node.setAttribute('aria-label', label);
    node.title = label;
  } else node.append(label);
  node.addEventListener('click', action);
  return node;
}
export function row(...parts) {
  const node = el('div','row');
  node.append(...parts);
  return node;
}
// Preserve selection, tab focus and scroll while polling identical data.
export function patch(node, key, build) {
  const signature = JSON.stringify(key);
  if (node.signature === signature) return;
  const focus = node.contains(document.activeElement) ? document.activeElement : null;
  const name = focus && (focus.getAttribute('aria-label') || focus.textContent);
  node.replaceChildren();
  build(node);
  node.signature = signature;
  if (name) {
    const target = [...node.querySelectorAll('button,input')].find(b=>
      (b.getAttribute('aria-label') || b.textContent) === name);
    (target || $('textarea')).focus({preventScroll:true});
  }
}
export function star(width=24) {
  const img = el('img');
  img.src='star.svg';
  img.width=img.height=width;
  img.alt='Synapse';
  return img;
}
export const unique = (op, thread, args={}) => ({op,thread,args,id:crypto.randomUUID()});
