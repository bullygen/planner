import {useEffect,useState} from 'react';
import type {DomainContext} from '../domain-fields.tsx';
import {ModulePanel} from './module-panel.tsx';
import ExperimentFields from '../experiment-fields.tsx';
import {inputContract} from '../input-contracts.ts';
import {readableName,shownJson} from '../../presentation.ts';
import type {Entity} from '../../api.ts';
import type {WorldActions} from '../../world/world-tools.tsx';
import {FieldValue} from '../../world/authoring-library.tsx';
import {modelSections} from './fields.ts';
import './blocks.css';

type Props={context?:DomainContext;preview?:(value:Entity|undefined)=>void;model:Entity;objectId?:string;editable:boolean;commit:(model:Entity)=>Promise<void>;label:string};
export function ModelFields({model,objectId,editable,commit,label,preview,context}:Props){
  const [draft,setDraft]=useState<Entity>();
  const [choice,setChoice]=useState('');
  const [json,setJson]=useState<string>();
  const [error,setError]=useState('');
  const [saving,setSaving]=useState(false);
  useEffect(()=>{
    if(!draft || !preview)return;
    preview(draft);
    return ()=>preview(undefined);
  },[draft,preview]);
  const data=draft ?? model;
  const sections=modelSections(model,objectId);
  const index=Number(choice)||0;
  const section=sections[index];
  if(!section)return null;
  const {title,path}=section;
  const value=inputContract.read(data,path);
  const change=(next:unknown)=>{setDraft(inputContract.replace(data,path,next));setError('');};
  function parse(){
    try{
      const changed=JSON.parse(json!);
      if(Array.isArray(changed)!==Array.isArray(value) || (value!==null && (changed===null || typeof changed!==typeof value)))
        throw Error('Сохраните тип раздела.');
      change(changed);setJson(undefined);
    }catch(reason){setError('Проверьте JSON. '+String(reason));}
  }
  async function apply(){
    if(!draft || saving || !editable || json!==undefined)return;
    setSaving(true);setError('');
    try{await commit(draft);setDraft(undefined);}
    catch(reason){setError(String(reason));}
    finally{setSaving(false);}
  }
  return <section className="block-settings" aria-label="Конфигурация входа">
    <h3>{label}</h3>
    {model.type==='ExperimentIntent' && !objectId && <details><summary>Численные параметры модели</summary>
      <ExperimentFields data={data} disabled={!editable||saving||json!==undefined} onChange={next=>setDraft(next as Entity)}/>
    </details>}
    {model.type==='ExperimentIntent' && context && <ModulePanel data={data} context={context}
      idPrefix="model" disabled={!editable||saving||json!==undefined} onChange={next=>setDraft(next as Entity)}/>}
    <label>Раздел модели<select value={index} disabled={saving || json!==undefined} onChange={event=>{setChoice(event.target.value);setError('');}}>
      {sections.map((entry,i)=><option key={i} value={i}>{entry.title}</option>)}
    </select></label>
    {json!==undefined ? <>
      <label>{title} (JSON)<textarea disabled={!editable} rows={13} spellCheck={false} value={json}
        onChange={event=>setJson(event.target.value)}/></label>
      {editable && <button type="button" onClick={parse}>Применить JSON</button>}
      <button type="button" onClick={()=>{setJson(undefined);setError('');}}>Вернуться к полям</button>
    </> : <>
      <FieldValue key={index} field={title} value={value} path={'/'+path.join('/')} disabled={!editable||saving} onChange={change} initialOpen/>
      {shownJson(value)===JSON.stringify(value,null,2) && <button type="button" disabled={saving}
        onClick={()=>setJson(JSON.stringify(value,null,2))}>Открыть JSON раздела</button>}
    </>}
    {editable && draft && <div>
      <button type="button" disabled={saving||json!==undefined} onClick={()=>void apply()}>Сохранить и подключить копию</button>
      <button type="button" disabled={saving} onClick={()=>{setDraft(undefined);setJson(undefined);setError('');}}>Отменить правки</button>
      <small>Исходный вход останется в проекте. Сохраните копию до перехода к другому блоку.</small>
    </div>}
    {error && <p role="alert">{readableName(error,'Проверьте параметры модели.')}</p>}
  </section>;
}

export function canCopyModel(actions:WorldActions,name:string){
  const path='/items/'+name.replace(/~/g,'~0').replace(/\//g,'~1');
  return !!(actions.editable && !actions.privatePreview && actions.context?.readPaths.some(
    scope=>!scope || scope===path || path.startsWith(scope+'/')));
}

export function ConnectedFields({actions,input,objectId}:{actions:WorldActions;input?:Entity;objectId?:string}){
  const {world,context,selection}=actions;
  if(!world || !context || !input || !selection)return null;
  const bindings=world.data.model_bindings ?? [];
  const first=bindings.findIndex(row=>row.input_ref===input.name);
  if(first<0)return null;
  return <ModelFields key={JSON.stringify([input.name,objectId,selection,context.revision,actions.privatePreview])}
    context={context} model={input} objectId={objectId} preview={actions.previewModel} label={'Физическая модель «'+actions.labelFor(input.name)+'»'}
    editable={canCopyModel(actions,input.name)}
    commit={async model=>{
      const next=await actions.applyPhysical({world,models:{[input.name]:model}},context.revision);
      const copy=next.data.model_bindings?.[first]?.input_ref;
      if(copy && selection.id===input.name && ['model','science_profile','ground_drive'].includes(selection.section))
        actions.select({...selection,id:copy});
    }}/>;
}
