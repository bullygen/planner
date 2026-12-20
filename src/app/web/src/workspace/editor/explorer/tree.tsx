import {useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode} from 'react';
import {Check, ChevronDown, ChevronRight, Copy, Download, Ellipsis, FilePlus2,
  Folder, FolderOpen, ListCollapse, Pencil, Trash2, X} from '../icons.ts';
import {diagnosticText,inputFilename} from '../../../presentation.ts';
import {FileIcon, Tool} from '../actions.tsx';
import {copyName, filename, parent, pathError, rows, type Entry} from './tree.ts';
import './tree.css';

type Operation = 'create'|'rename'|'copy'|'delete';
type Props = {
  upload:ReactNode; download:(path:string)=>Promise<void>;
  paths:string[]; path:string; dirty:string[]; disabled:boolean;
  open:(path:string)=>void;
  change:(op:Operation,from:string,to:string)=>Promise<void>;
};
type Menu = {entry?:Entry; x:number; y:number};
type Edit = {op:Operation; from:string; name:string};
const actions = {
  create: [FilePlus2,'Новый файл',''],
  rename: [Pencil,'Переименовать','F2'],
  copy: [Copy,'Дублировать','Ctrl+D'],
  delete: [Trash2,'Удалить','Delete'],
} as const;

export default function Tree({upload,download,paths,path,dirty,open,change,disabled}:Props) {
  const [collapsed,fold]=useState(new Set<string>());
  const [cursor,point]=useState(path);
  const [menu,popup]=useState<Menu>();
  const [edit,write]=useState<Edit>();
  const [error,warn]=useState('');
  const [pending,wait]=useState(false);
  const [drag,dragging]=useState<string>();
  const [target,highlight]=useState<string>();
  const items=useRef(new Map<string,HTMLDivElement>());
  const panel=useRef<HTMLDivElement>(null);
  const field=useRef<HTMLInputElement>(null);
  const blocked=disabled||pending;
  const visible=useMemo(()=>rows(paths,collapsed),[paths,collapsed]);
  const active=visible.find(row=>row.path===cursor)??visible[0];

  function focus(name:string){
    point(name);
    items.current.get(name)?.focus();
  }
  useEffect(()=>{
    point(path);
    fold(prev=>new Set([...prev].filter(dir=>!path.startsWith(dir+'/'))));
  },[path]);
  useEffect(()=>{
    if(!edit && active?.path===path) items.current.get(path)?.scrollIntoView({block:'nearest'});
  },[active?.path,path,edit]);
  useLayoutEffect(()=>{
    if(!menu) return;
    const element=panel.current!;
    const box=element.getBoundingClientRect();
    element.style.left=Math.max(4,Math.min(menu.x,innerWidth-box.width-4))+'px';
    element.style.top=Math.max(4,Math.min(menu.y,innerHeight-box.height-4))+'px';
    element.querySelector('button')?.focus();
    function outside(e:Event){if(!element.contains(e.target as Node)) popup(undefined);}
    document.addEventListener('pointerdown',outside);
    return ()=>document.removeEventListener('pointerdown',outside);
  },[menu]);
  useLayoutEffect(()=>{
    const input=field.current;
    if(!input || !edit) return;
    input.focus();
    const start=input.value.lastIndexOf('/')+1, dot=input.value.lastIndexOf('.');
    input.setSelectionRange(start,dot>start?dot:input.value.length);
    input.scrollIntoView({block:'nearest'});
  },[edit?.op,edit?.from]);

  function toggle(folder:string){
    const next=new Set(collapsed);
    if(next.has(folder)) next.delete(folder); else next.add(folder);
    fold(next);
  }
  function begin(op:Operation,entry?:Entry){
    popup(undefined);warn('');
    const from=entry?.path??'';
    const dir=entry?.folder?from:parent(from);
    if(op==='create' && collapsed.has(dir)) toggle(dir);
    const name=op==='create'?(dir?dir+'/':''):op==='copy'?copyName(from,paths):from;
    write({op,from:op==='create'?dir:from,name});
  }
  function cancel(){
    write(undefined);warn('');
    requestAnimationFrame(()=>focus(active?.path??path));
  }
  async function submit({op,from,name}:Edit){
    if(blocked) return;
    if(op==='rename' && name===from){cancel();return;}
    const issue=op==='delete'?'':pathError(name,paths);
    if(issue){warn(issue);field.current?.focus();return;}
    wait(true);warn('');
    try{
      await change(op,op==='create'?'':from,op==='delete'?'':name);
      write(undefined);
      if(op!=='delete') requestAnimationFrame(()=>focus(name));
    }catch(reason){
      warn(reason instanceof Error?reason.message:diagnosticText('1987_UI_FILE_SAVE_FAILED: Изменение не сохранено.'));
    }finally{wait(false);}
  }
  function show(entry?:Entry,x?:number,y?:number){
    if(blocked || edit) return;
    const rect=entry&&items.current.get(entry.path)?.getBoundingClientRect();
    if(entry) point(entry.path);
    popup({entry,x:x??rect?.left??0,y:y??rect?.bottom??0});
  }
  function keys(event:KeyboardEvent,entry:Entry,index:number){
    if(blocked||edit||event.target!==event.currentTarget) return;
    const {folder,path:name}=entry, closed=collapsed.has(name);
    const move=(i:number)=>focus(visible[Math.max(0,Math.min(i,visible.length-1))].path);
    switch(event.key){
      case 'ArrowDown': move(index+1); break;
      case 'ArrowUp': move(index-1); break;
      case 'Home': move(0); break;
      case 'End': move(visible.length-1); break;
      case 'ArrowLeft':
        if(folder&&!closed) toggle(name);
        else if(parent(name)) focus(parent(name));
        break;
      case 'ArrowRight':
        if(folder){if(closed) toggle(name);else move(index+1);}
        break;
      case 'Enter': case ' ': if(folder) toggle(name);else open(name);break;
      case 'Insert': begin('create',entry);break;
      case 'F2': if(!folder) begin('rename',entry);break;
      case 'Delete': if(!folder && paths.length>1) begin('delete',entry);break;
      case 'ContextMenu': show(entry);break;
      case 'F10': if(!event.shiftKey)return;show(entry);break;
      default:
        if(!event.ctrlKey||event.key.toLowerCase()!=='d'||folder) return;
        begin('copy',entry);
    }
    event.preventDefault();event.stopPropagation();
  }
  const editing=edit && <form className="tree-edit" onSubmit={event=>{event.preventDefault();void submit(edit);}}
    onKeyDown={event=>{if(event.key==='Escape'){event.preventDefault();cancel();}}}>
    {edit.op==='delete'?<div role="alertdialog" aria-label="Удаление файла">
      <span>Удалить {inputFilename(edit.from)}?</span>
      <button type="button" disabled={blocked} autoFocus onClick={cancel}>Отмена</button>
      <button type="submit" className="tree-danger" disabled={blocked}>Удалить</button>
    </div>:<>
      <input ref={field} aria-label="Имя файла" placeholder="Имя файла" title="Путь от корня проекта" value={edit.name}
        disabled={blocked} onChange={event=>{write({...edit,name:event.target.value});warn('');}}/>
      <Tool icon={Check} label="Подтвердить" type="submit" shortcut="Enter" disabled={blocked}/>
      <Tool icon={X} label="Отмена" shortcut="Esc" disabled={blocked} onClick={cancel}/>
    </>}
  </form>;
  const menus:Operation[]=menu?.entry&&!menu.entry.folder?['create','rename','copy','delete']:['create'];
  return <section className="ide-tree" aria-label="Файлы" data-drop={target===''}
    onContextMenu={event=>{event.preventDefault();show(undefined,event.clientX,event.clientY);}}
    onDragOver={event=>{
      if(!drag||blocked)return;
      const folder=(event.target as HTMLElement).closest<HTMLElement>('[data-folder]')?.dataset.folder??'';
      event.preventDefault();highlight(folder);
      event.dataTransfer.dropEffect=folder===parent(drag)?'none':'move';
    }}
    onDragLeave={event=>{if(!event.currentTarget.contains(event.relatedTarget as Node|null))highlight(undefined);}}
    onDrop={event=>{
      event.preventDefault();
      if(drag && target!==undefined && target!==parent(drag))
        void submit({op:'rename',from:drag,name:(target?target+'/':'')+filename(drag)});
      dragging(undefined);highlight(undefined);
    }}>
    <div className="tree-head"><strong>Файлы</strong>{upload}
      <Tool icon={FilePlus2} label="Новый файл" disabled={blocked||!!edit} onClick={()=>begin('create')}/>
      <Tool icon={ListCollapse} label="Свернуть папки" disabled={blocked||!!edit}
        onClick={()=>fold(new Set(rows(paths,new Set()).filter(row=>row.folder).map(row=>row.path)))}/>
    </div>
    {error && <div role="alert">{error}</div>}
    <div className="tree-scroll">
      {edit?.from===''&&editing}
      <div role="tree" aria-label="Файлы проекта" aria-disabled={blocked}>
        {visible.map((row,i)=>{
          const {folder,path:name,level}=row;
          const expanded=folder&&!collapsed.has(name);
          const title=inputFilename(name);
          return <div key={name}>
            {(!folder&&edit?.from===name)?editing:
            <div role="treeitem" data-path={name} data-folder={folder?name:parent(name)}
              aria-label={inputFilename(row.name)} aria-level={level} aria-expanded={folder?expanded:undefined}
              aria-selected={!folder&&path===name} title={title} data-drop={folder&&target===name}
              style={{paddingLeft:8+Math.min(level-1,8)*14}}
              ref={node=>{if(node)items.current.set(name,node);else items.current.delete(name);}}
              tabIndex={!blocked&&active===row?0:-1}
              onFocus={()=>point(name)} onKeyDown={event=>keys(event,row,i)}
              onClick={()=>{if(!blocked&&!edit){focus(name);if(folder)toggle(name);else open(name);}}}
              onContextMenu={event=>{event.preventDefault();event.stopPropagation();show(row,event.clientX,event.clientY);}}
              draggable={!folder&&!blocked&&!edit}
              onDragStart={event=>{event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('application/x-aps-file',name);dragging(name);}}
              onDragEnd={()=>{dragging(undefined);highlight(undefined);}}>
              {folder?<>{expanded?<ChevronDown/>:<ChevronRight/>}{expanded?<FolderOpen/>:<Folder/>}</>:
                <><span className="tree-spacer"/><FileIcon path={name}/></>}
              <span className="tree-name">{inputFilename(row.name)}</span>
              {dirty.includes(name)&&<span className="tree-dirty" title="Не сохранено"/>}
              <Tool icon={Ellipsis} label={'Действия с '+title} shortcut="Shift+F10"
                disabled={blocked||!!edit} tabIndex={-1} onClick={event=>{event.stopPropagation();show(row);}}/>
            </div>}
            {folder&&edit?.from===name&&editing}
          </div>;
        })}
      </div>
    </div>
    {menu&&<div ref={panel} className="tree-menu" role="menu" aria-label="Действия с файлами"
      onBlur={event=>{if(!event.currentTarget.contains(event.relatedTarget)) popup(undefined);}}
      onKeyDown={event=>{
        if(event.key==='Escape'){popup(undefined);focus(menu.entry?.path??path);}
        if(event.key==='ArrowDown'||event.key==='ArrowUp'){
          event.preventDefault();
          const list=Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('button:enabled'));
          list[(list.indexOf(event.target as HTMLButtonElement)+(event.key==='ArrowDown'?1:-1)+list.length)%list.length]?.focus();
        }
      }}>
      {menu.entry && !menu.entry.folder && <button role="menuitem" onClick={()=>{
        popup(undefined);void download(menu.entry!.path);
      }}><Download/>Скачать файл</button>}
      {menus.map(op=>{
        const [Icon,label,key]=actions[op];
        return <button key={op} role="menuitem" title={label} aria-label={label} className={op==='delete'?'tree-danger':''}
          disabled={blocked||op==='delete'&&paths.length<2} onClick={()=>begin(op,menu.entry)}>
          <Icon/>{label}<kbd>{key}</kbd>
        </button>;
      })}
    </div>}
  </section>;
}
