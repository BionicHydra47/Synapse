import {$,el,button,glyph} from './view.js';

export function rail() {
  const narrow=matchMedia('(max-width: 899px)');
  const nav=$('#rail'), main=$('main'), shade=$('.shade');
  const input=$('.compose textarea');
  let folded=false;
  function show(visible) {
    nav.hidden=!visible;
    shade.hidden=!(visible && narrow.matches);
    main.inert=!shade.hidden;
    $('#expand').setAttribute('aria-expanded',String(visible));
  }
  function dismiss() {
    if (!shade.hidden) {
      show(false);
      input.focus({preventScroll:true});
    }
  }
  $('#collapse').onclick=()=>{
    if(!narrow.matches) folded=true;
    show(false);
    input.focus({preventScroll:true});
  };
  $('#expand').onclick=()=>{
    if(!narrow.matches) folded=false;
    show(true);
    $('#collapse').focus();
  };
  shade.onclick=dismiss;
  narrow.onchange=()=>{
    const active=nav.contains(document.activeElement);
    show(!narrow.matches && !folded);
    if(active && nav.hidden) input.focus({preventScroll:true});
  };
  show(!narrow.matches);
  document.addEventListener('keydown',event=>{
    if (event.key==='Escape' && !event.defaultPrevented && !event.isComposing && !$('dialog').open && !shade.hidden) {
      event.preventDefault();
      dismiss();
    }
  });
  return dismiss;
}

// Leaving the appearance row diagonally must not close its child menu.
// Only an explicit choice, an outside click or one level of Escape closes it.
export function attachMenu(items,theme) {
  const trigger=$('#more'), input=$('.compose textarea'), dialog=$('dialog');
  const root=el('div','menus'), main=el('div'), sub=el('div');
  root.hidden=sub.hidden=true;
  main.setAttribute('aria-label','设置');
  sub.setAttribute('aria-label','外观');
  root.append(main,sub);
  document.body.append(root);
  const narrow=matchMedia('(max-width:899px)');
  let appearance, returnTo;
  function close(focus=true) {
    root.hidden=true;
    trigger.setAttribute('aria-expanded','false');
    if (focus) (narrow.matches ? trigger : input).focus({preventScroll:true});
  }
  function item(name,action,icon) {
    const choice=button(name,action,icon);
    choice.setAttribute('role','menuitem');
    choice.tabIndex=-1;
    return choice;
  }
  function back() {
    main.hidden=false;
    sub.hidden=true;
    appearance.setAttribute('aria-expanded','false');
    appearance.focus();
  }
  function enter(focus) {
    if (sub.hidden) {
      sub.replaceChildren();
      if(narrow.matches)sub.append(item('返回设置',back,'back'));
      for (const [value,label] of [['snow','浅色'],['ink','深色']]) {
        const current=value===document.documentElement.dataset.theme;
        const choice=item(label,()=>{theme(value);close()},current?'check':'');
        choice.setAttribute('role','menuitemradio');
        choice.setAttribute('aria-checked',String(current));
        sub.append(choice);
      }
      sub.hidden=false;
      main.hidden=narrow.matches;
      appearance.setAttribute('aria-expanded','true');
    }
    if(focus)sub.querySelector('[aria-checked=true]').focus();
  }
  function open(focusIndex=0) {
    if (!root.hidden)return close();
    returnTo=null;
    main.replaceChildren(...items.map(([name,action,icon],index)=>{
      const row=item(name,()=>{
        if(!action)return enter(true);
        close(false);
        action();
        if(dialog.open)returnTo=index;
      },icon);
      if(!action) {
        appearance=row;
        row.append(glyph('chevron'));
        row.setAttribute('aria-haspopup','menu');
        row.setAttribute('aria-expanded','false');
        row.onpointerenter=event=>{
          if(event.pointerType==='mouse' && !narrow.matches)enter(false);
        };
      }
      return row;
    }));
    root.hidden=main.hidden=false;
    sub.hidden=true;
    trigger.setAttribute('aria-expanded','true');
    main.children[focusIndex].focus();
  }
  dialog.addEventListener('cancel',event=>{
    if(returnTo==null)return;
    event.preventDefault();
    const index=returnTo;
    dialog.close();
    if($('#rail').hidden)$('#expand').click();
    open(index);
  });
  dialog.addEventListener('close',()=>{if(!dialog.open)returnTo=null});
  for(const column of [main,sub]){
    column.setAttribute('role','menu');
    column.onkeydown=event=>{
      const list=[...column.children];
      const index=list.indexOf(event.target);
      switch(event.key) {
        case 'ArrowDown': list[(index+1)%list.length].focus();break;
        case 'ArrowUp': list[(index+list.length-1)%list.length].focus();break;
        case 'Home': list[0].focus();break;
        case 'End': list.at(-1).focus();break;
        case 'ArrowRight': if(event.target===appearance)enter(true);break;
        case 'ArrowLeft': if(!sub.hidden)back();break;
        case 'Escape': if(!sub.hidden)back();else close();break;
        case 'Tab': close();return;
        default:return;
      }
      event.preventDefault();
      event.stopPropagation();
    };
  }
  trigger.onclick=()=>open();
  trigger.onkeydown=event=>{
    if(event.key==='ArrowDown'){event.preventDefault();open()}
  };
  narrow.addEventListener('change',()=>{if(!root.hidden)close(false)});
  for (const name of ['pointerdown','focusin']) document.addEventListener(name,event=>{
    if (!root.hidden && !root.contains(event.target) && !trigger.contains(event.target)) close(false);
  });
}
