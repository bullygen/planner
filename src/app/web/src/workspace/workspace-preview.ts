import {useEffect, useRef, useState} from 'react';
import {ApiError, branchUrl, projectUrl, request, type Entity} from '../api.ts';
import type {Pipeline} from '../workflow/graph.ts';
import type {World} from '../world/world.ts';

export type PreviewWorld = {world: World; models: Record<string,Entity>; path?: string};
export type BoardDraft = {graph?: Pipeline; bindings?: Record<string,string>; worlds?: Record<string,PreviewWorld>};
type Link = {workspace_id: string; graph_name: string; base_revision: string; head_commit: string};
type BoardProjection = {graph: Pipeline; bindings: Record<string,string>; worlds: Record<string,PreviewWorld>;
  files?:Record<string,string>; graph_path?:string};
type Update = Partial<BoardProjection> & {status: 'ready'|'incomplete'|'clear'; cursor:number; message?:string};
type Incoming = {view:BoardProjection|null; message:string};
const empty:Incoming={view:null,message:''};

async function read<T>(path:string,signal:AbortSignal):Promise<T|null> {
  const response=await fetch(path,{credentials:'same-origin',headers:{Accept:'application/json'},signal});
  if(response.status===204)return null;
  const data=await response.json();
  if(!response.ok)throw new ApiError(response.status,data);
  return data as T;
}

export function useWorkspacePreview(project:string,branch:string,graph:string|null,revision:string|null,
    draft:BoardDraft|null) {
  const [link,setLink]=useState<Link|null>(null),[incoming,setIncoming]=useState<Incoming>(empty);
  const [sendError,setSendError]=useState('');
  const [client]=useState(()=>crypto.randomUUID?.()??Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,'0')).join(''));
  const sequence=useRef(0),posted=useRef(false);
  const pending=useRef(new Set<Promise<void>>());
  const scope=branchUrl(project,branch),root=projectUrl(project)+'/workspaces/';
  useEffect(()=>{
    const controller=new AbortController();
    let joined:Link|null=null, cursor=0, timer:ReturnType<typeof setTimeout>, checking=false;
    setLink(null);setIncoming(empty);setSendError('');
    if(!graph || !revision)return;
    const signal=controller.signal;
    async function poll(){
      if(checking || signal.aborted)return;
      checking=true;
      clearTimeout(timer);
      try{
        if(!joined){
          const found=await read<Link>(scope+'/live-preview?'+new URLSearchParams({graph_name:graph!}),signal);
          if(signal.aborted || !found || found.graph_name!==graph || found.base_revision!==revision)return;
          joined=found;cursor=0;setLink(found);
        }
        const query=new URLSearchParams({side:'board',client_id:client,after:String(cursor),graph_name:joined.graph_name,
          base_revision:joined.base_revision,head_commit:joined.head_commit});
        const data=await read<Update>(root+joined.workspace_id+'/live-preview?'+query,signal);
        if(signal.aborted || !data || data.cursor<=cursor)return;
        cursor=data.cursor;
        if(data.status==='clear')setIncoming(empty);
        else if(data.status==='incomplete')setIncoming(before=>({...before,message:data.message||'Ввод в IDE ещё не завершён.'}));
        else if(data.graph && data.bindings && data.worlds)setIncoming({view:{
          graph:data.graph,bindings:data.bindings,worlds:data.worlds,files:data.files,graph_path:data.graph_path},message:''});
      }catch(reason){
        if(!signal.aborted){
          joined=null;setLink(null);cursor=0;setIncoming(empty);
          if(reason instanceof ApiError && reason.status===403)controller.abort();
        }
      }finally{
        checking=false;
        if(!signal.aborted)timer=setTimeout(()=>void poll(),joined?350:1500);
      }
    }
    const wake=()=>{if(!document.hidden)void poll();};
    document.addEventListener('visibilitychange',wake);
    void poll();
    return ()=>{document.removeEventListener('visibilitychange',wake);controller.abort();clearTimeout(timer);};
  },[scope,root,client,graph,revision]);

  useEffect(()=>{
    if(!link)return;
    const {workspace_id,...base}=link,address=root+workspace_id+'/live-preview';
    function clear(){
      if(!posted.current)return;
      posted.current=false;
      void request(address,{...base,side:'board',client_id:client,seq:++sequence.current,clear:true}).catch(()=>{});
    }
    window.addEventListener('pagehide',clear);
    return ()=>{window.removeEventListener('pagehide',clear);clear();};
  },[root,link,client]);
  useEffect(()=>{
    if(!link || link.graph_name!==graph || link.base_revision!==revision || !draft && !posted.current)return;
    let active=true;
    const {workspace_id,...base}=link;
    const timer=setTimeout(()=>{
      posted.current=!!draft;
      const body={...base,side:'board',client_id:client,seq:++sequence.current,...(draft?{board:draft}:{clear:true})};
      const post=request(root+workspace_id+'/live-preview',body).then(()=>{if(active)setSendError('');})
        .catch(reason=>{if(active)setSendError(String(reason));});
      pending.current.add(post);
      void post.finally(()=>pending.current.delete(post));
    },180);
    return ()=>{active=false;clearTimeout(timer);};
  },[root,link,graph,revision,draft,client]);
  const current=link?.graph_name===graph && link.base_revision===revision;
  function beforeSave(){
    // A new revision invalidates this preview. Do not clear the old base after publication.
    posted.current=false;
    return Promise.all(pending.current);
  }
  return {beforeSave,view:current?incoming.view:null,message:current?(incoming.message||sendError):''};
}
