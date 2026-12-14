import {useEffect,useState} from 'react';
import {read} from '../workspace-preview.ts';
import type {Workspace} from '../browser-editor.tsx';

type Board={cursor:number;status:string;line_changes?:Record<string,number[][]>;files?:Record<string,string>;message?:string;head_commit:string};
export function useBoard(base:string,{graph_name,base_revision,head_commit}:Workspace,client:string,enabled:boolean){
  const [board,set]=useState<Board|null>(null);
  useEffect(()=>{
    set(null);
    if(!enabled||!graph_name)return;
    const controller=new AbortController();
    const {signal}=controller;
    let timer:ReturnType<typeof setTimeout>,cursor=0;
    async function poll(){
      const query=new URLSearchParams({side:'editor',after:String(cursor),client_id:client,graph_name,base_revision,head_commit});
      try{
        const data=await read<Board>(base+'/live-preview?'+query,signal);
        if(data&&!signal.aborted&&data.cursor>cursor){
          cursor=data.cursor;
          set(data.status==='clear'?null:data);
        }
      }catch{
        if(!signal.aborted)set(null);
      }finally{
        if(!signal.aborted)timer=setTimeout(()=>void poll(),400);
      }
    }
    void poll();
    return ()=>{controller.abort();clearTimeout(timer);};
  },[base,graph_name,base_revision,head_commit,client,enabled]);
  return board?.head_commit===head_commit?board:null;
}
