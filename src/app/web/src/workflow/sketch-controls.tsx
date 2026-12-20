import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import {FileInput,FileOutput,X} from '../workspace/editor/icons.ts';
import { requestId } from '../request-id.ts';
import {useState} from 'react';
import {projectUrl,request,type Branch,type Entity} from '../api.ts';
import type {World} from '../world/world.ts';
import type {Pipeline,Positions} from './graph.ts';

export type Sketch = {world:World; graph:Pipeline; bindings:Record<string,string>; positions:Positions; world_positions:Positions};
export type ReturnedSketch=Sketch & {models:Record<string,Entity>;revision:string;version:number};
type Workspace={id:string;version:number;files:Record<string,unknown>};

export default function SketchControls({project,branch,graph,sketch,apply}:
  {project:string;branch:Branch;graph:string;sketch:Sketch|null;apply:(value:ReturnedSketch)=>Promise<void>}){
  const [pending,setPending]=useState(false),[message,notify]=useState('');
  const key='sketch-edit:'+project+':'+branch.branch_id;
  async function transfer(direction:'send'|'read'){
    setPending(true);notify('');
    try{
      const path=projectUrl(project)+'/workspaces';
      const box=await request<Workspace>(path,{branch_id:branch.branch_id,revision:branch.revision,graph_name:graph});
      const saved=sessionStorage.getItem(key),lease=saved && JSON.parse(saved);
      const url=path+'/'+box.id+'/sketch';
      if(direction==='send'){
        if(!sketch)return;
        if(box.files['sketch/board.py'] && (!lease || lease.id!==box.id || lease.version!==box.version))
          throw Error(diagnosticText('2158_UI_SKETCH_EXISTS: В IDE уже есть эскиз. Сначала верните его на доску, чтобы сохранить правки.'));
        const result=await request<{version:number}>(url,{version:box.version,revision:branch.revision,...sketch},requestId());
        sessionStorage.setItem(key,JSON.stringify({id:box.id,version:result.version,drawing:JSON.stringify(sketch)}));
        window.dispatchEvent(new CustomEvent('aps-sketch',{detail:box.id}));
        notify('Эскиз передан. Откройте в IDE папку sketch и сохраните изменённый файл кнопкой «Сохранить файлы».');
      }else{
        if(!box.files['sketch/board.py'])throw Error(diagnosticText('2159_UI_SKETCH_MISSING: Сначала передайте эскиз с доски.'));
        if(lease?.drawing && sketch && JSON.stringify(sketch)!==lease.drawing)
          throw Error(diagnosticText('2157_UI_SKETCH_BOARD_CHANGED: Доска изменилась после передачи. Сохраните местную правку перед возвратом эскиза.'));
        const result=await request<ReturnedSketch>(url);
        if(result.revision!==branch.revision)throw Error(diagnosticText('2160_UI_SKETCH_PROJECT_CHANGED: Проект изменился после передачи эскиза. Сверьте его исходники в IDE.'));
        await apply(result);
        sessionStorage.setItem(key,JSON.stringify({id:box.id,version:result.version}));
        notify('Эскиз из IDE возвращён на доску.');
      }
    }catch(error){notify(String(error));}finally{setPending(false);}
  }
  return <section className="ide-sketch" aria-label="Обмен эскизом с IDE"><button disabled={pending||!sketch} onClick={()=>void transfer('send')} title="Передать эскиз в IDE" aria-label="Передать эскиз в IDE"><FileInput size={17}/></button>
    <button disabled={pending} onClick={()=>void transfer('read')} title="Вернуть эскиз из IDE" aria-label="Вернуть эскиз из IDE"><FileOutput size={17}/></button>
    {message && <p role="status">{message}<button aria-label="Закрыть сообщение" title="Закрыть сообщение" onClick={()=>notify('')}><X size={15}/></button></p>}</section>;
}
