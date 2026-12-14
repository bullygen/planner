import {useEffect, useMemo, useRef} from 'react';
import {useQuery} from '@tanstack/react-query';
import ChevronRight from 'lucide-react/icons/chevron-right';
import FileText from 'lucide-react/icons/file-text';
import Folder from 'lucide-react/icons/folder';
import {projectUrl, request} from '../api.ts';
import type {ReferenceTarget} from './reference.tsx';
import './manual-tree.css';

type Page = {id:string; title:string};
type Directory = {folders: Map<string,Directory>; pages:Page[]};
type Selection = {current?:string; onSelect:(target:ReferenceTarget)=>void};

async function manuals(project:string) {
  const pages:Page[]=[];
  for(let offset=0;;) {
    const {entries,total}=await request<{entries:Page[];total:number}>(
      projectUrl(project)+'/reference?limit=200&offset='+offset);
    pages.push(...entries.filter(entry=>entry.id.startsWith('docs/')));
    offset+=entries.length;
    if(!entries.length || offset>=total)return pages;
  }
}

function directory():Directory {
  return {folders:new Map(),pages:[]};
}

function tree(pages:Page[]) {
  const root=directory();
  for(const page of pages){
    let parent=root;
    for(const name of page.id.split('/').slice(1,-1)){
      if(!parent.folders.has(name))parent.folders.set(name,directory());
      parent=parent.folders.get(name)!;
    }
    parent.pages.push(page);
  }
  return root;
}

function Contents({folder,path,current,onSelect}:Selection & {folder:Directory;path:string}){
  return <>
    {Array.from(folder.folders,([name,child])=>{
      const id=path+'/'+name;
      return <details key={id} data-folder={id}>
        <summary title={id}><ChevronRight/><Folder/>{name}</summary>
        <div><Contents folder={child} path={id} current={current} onSelect={onSelect}/></div>
      </details>;
    })}
    {folder.pages.map(({id,title})=><button key={id} data-document={id} aria-current={current===id?'page':undefined}
      title={title+' · '+id} onClick={()=>onSelect({id})}>
      <FileText/><span>{id.split('/').at(-1)}<small>{title}</small></span>
    </button>)}
  </>;
}

export default function ManualTree({project,current,onSelect}:Selection & {project:string}){
  const root=useRef<HTMLElement>(null);
  const pages=useQuery({queryKey:['manual-tree',project],queryFn:()=>manuals(project),staleTime:Infinity});
  const folder=useMemo(()=>tree(pages.data??[]),[pages.data]);
  useEffect(()=>{
    const selected=root.current?.querySelector('[aria-current=page]');
    if(!selected)return;
    for(let node=selected.parentElement;node && node!==root.current;node=node.parentElement){
      if(node instanceof HTMLDetailsElement)node.open=true;
    }
    selected.scrollIntoView({block:'nearest'});
  },[folder,current]);
  if(pages.error)return <p role="alert">{pages.error.message}</p>;
  if(!pages.data)return <small>Загрузка оглавления…</small>;
  return <nav ref={root} aria-label="Файлы документации" className="manual-tree">
    <Contents folder={folder} path="docs" current={current} onSelect={onSelect}/>
  </nav>;
}
