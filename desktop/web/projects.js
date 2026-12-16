import {$,el,row,button,patch,glyph} from './view.js';
import {stem} from './receipts.js';
import {nameOf,status,taskKey} from './work.js';

export function projects(ctx,work) {
  const collapsed=new Set();
  let archiveOpen=false, manager;
  const groups=()=>ctx.state.unified?.projects || [];

  function editor(project) {
    const panel=ctx.openPanel(project?'修改项目名称':'新建项目');
    const form=el('form','project-form');
    const label=el('label','field','项目名称');
    const name=el('input');
    name.required=true;
    name.value=project?.name || '';
    label.append(name);
    const save=el('button','primary',project?'保存名称':'创建项目');
    form.append(label,row(save,button('取消',ctx.close)));
    panel.append(form);
    form.onsubmit=async event=>{
      event.preventDefault();
      if(!name.value.trim()) {
        $('#problem').textContent='请填写项目名称。';
        name.focus();
        return;
      }
      save.disabled=true;
      const args=project?{action:'rename',project:project.id}:{action:'create'};
      await ctx.act('project',{...args,name:name.value.trim()},({project:id})=>{
        collapsed.delete(id);
        ctx.close();
      });
      save.disabled=false;
    };
    name.focus();
    name.select();
  }
  $('#create').onclick=()=>editor();

  function manage(project) {
    const panel=ctx.openPanel(project.name);
    const actions=row(
      button('改名',()=>editor(project),'edit'),
      button('归档项目',()=>ctx.act('project',{action:'archive',project:project.id},ctx.close),'archive')
    );
    const list=el('div');
    panel.append(actions,el('p','muted','归档会收起项目，工作和文件仍然保留。'),list);
    manager={project:project.id,list};
    showWork(project);
  }
  function showWork(project) {
    const host=manager.list;
    patch(host,[project,work.list()],node=>{
      if(!work.list().length) node.append(el('p','muted','有了工作，就可以在这里关联。'));
      for(const task of work.list()){
        const linked=project.tasks.includes(task.id);
        const section=el('section','record');
        section.setAttribute('aria-label',nameOf(task));
        const title=el('h3','',nameOf(task)+' · '+status(task));
        const action=button(linked?'移出项目':'关联工作',async()=>{
          action.disabled=true;
          const args={action:linked?'unlink':'link',project:project.id,...taskKey(task)};
          await ctx.act('project',args,()=>{
            $('#problem').replaceChildren();
            collapsed.delete(project.id);
          });
          action.disabled=false;
        },linked?'close':'link',linked?'':'accent');
        section.append(title,el('p','literal',task.goal),row(action));
        node.append(section);
      }
    });
  }
  function group(project,current) {
    const section=el('section','group');
    const content=el('div','nested');
    const toggle=button('',()=>{
      if(collapsed.has(project.id)) collapsed.delete(project.id);
      else collapsed.add(project.id);
      expand();
    },'project','toggle');
    toggle.append(el('span','',project.name),glyph('chevron'));
    const expand=()=>{
      content.hidden=collapsed.has(project.id);
      toggle.setAttribute('aria-expanded',String(!content.hidden));
    };
    expand();
    const edit=button('管理'+project.name,()=>manage(project),'dots','icon');
    section.append(row(toggle,edit),content);
    for(const task of work.list().filter(t=>project.tasks.includes(t.id))) {
      const file=button('',()=>task.artifact?work.openFile(task):work.history(task),'paper');
      const name=stem(nameOf(task));
      file.append(el('span','',name));
      file.title=task.goal;
      file.setAttribute('aria-label',name+'，'+status(task));
      if(task.id===current)file.setAttribute('aria-current','true');
      if(task.state==='paused')file.append(glyph('pause'));
      content.append(file);
    }
    if(!content.childElementCount)content.append(button('关联工作',()=>manage(project),'link'));
    return section;
  }
  function render(current) {
    $('#groups').hidden=!Array.isArray(ctx.state.unified?.projects);
    if($('#groups').hidden)return;
    const list=groups();
    patch($('#projects'),[list,current,work.list(),archiveOpen],node=>{
      for(const project of list.filter(p=>!p.archived))node.append(group(project,current));
      const archived=list.filter(p=>p.archived);
      if(archived.length) {
        const toggle=button('已归档',()=>{archiveOpen=!archiveOpen;render(current)},'archive','archives');
        toggle.setAttribute('aria-expanded',String(archiveOpen));
        node.append(toggle);
        if(archiveOpen)for(const project of archived) {
          const restore=button('恢复',()=>ctx.act('project',{action:'restore',project:project.id},()=>{
            collapsed.delete(project.id);
          }));
          restore.setAttribute('aria-label','恢复'+project.name);
          node.append(row(el('span','',project.name),restore));
        }
      }
    });
    if(manager?.list.isConnected && $('dialog').open) {
      const selected=list.find(p=>p.id===manager.project);
      if(selected)showWork(selected);
    } else manager=null;
  }
  return {render};
}
