import {useRef,useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {request} from '../api.ts';
import {readableName} from '../presentation.ts';
export type ScanScope={id:string;goal:string};
export type PlotField={id:string;label:string;unit:string|null;source:string;input_ref?:string;participant_title?:string;role?:string;line_shape?:'hv'|'linear';kind?:'number'|'switch'|'category';constraint_goals?:string[]};
export const baselinePanel='panel:baselines';
export const rulePanel='panel:constraints', tablePanel='panel:conditions', networkPanel='panel:network';

export function useCalendarFields({address,step,variant}:{address:string;step:string|null;variant?:string},enabled=true){
  const params=new URLSearchParams();
  if(step!==null)params.set('step',step);
  if(variant!==undefined)params.set('variant',variant);
  const url=address+'/series?'+params;
  const fields=useQuery({queryKey:['calendar-fields',url],enabled,staleTime:Infinity,
    queryFn:()=>request<{fields:PlotField[];spatial?:string[];baseline_datasets?:string[]}>(url)});
  return {url,params,fields};
}

export function LanePicker({choices,hidden,change}:{choices:{id:string;title:string}[];hidden:Set<string>;change:(next:Set<string>)=>void}) {
  return <section className="chart-picker" aria-label="Дорожки расписания">
    <button disabled={!hidden.size} onClick={()=>change(new Set())}>Показать все</button>
    <div className="chart-checklist">
      {choices.map(({id,title})=><label key={id}><input type="checkbox" checked={!hidden.has(id)} onChange={event=>{
        const next=new Set(hidden);
        if(event.target.checked)next.delete(id);else next.add(id);
        change(next);
      }}/>{title}</label>)}
      {!choices.length && <p>В этом интервале нет действий.</p>}
    </div>
  </section>;
}

export const cleanField=(s:string)=>readableName(s).replaceAll(' / ', ', ').replace(/([a-z])_(?=[a-z])/g,'$1 ');
export function plotSource(field:PlotField, fields:PlotField[]) {
  const ambiguous=fields.some(other=>other.id!==field.id && other.label===field.label && other.source!==field.source
    && other.participant_title===field.participant_title);
  const participant=readableName(field.participant_title,'');
  return [participant,ambiguous && readableName(field.source,'Источник')].filter(Boolean).join(', ');
}
function groupFor(f:PlotField){
  if(f.id.startsWith('panel:'))return 'Диагностика';
  if(f.id.includes('/values:') && (f.label.includes('phases') || f.label.includes('axis_motion') || f.label.split(' / ').length>3))return 'Дополнительные поля';
  if(f.source.startsWith('Предел ресурса') || f.source.startsWith('Ресурсы'))return 'Ресурсы';
  if(f.source.includes('GDS') || f.source.startsWith('Пригодность'))return 'Ограничения и пригодность';
  if(f.source==='План')return 'План';
  if(f.source.startsWith('Научные') || f.source==='Продукт данных')return 'Измерения';
  return 'Цифровые двойники';
}

function ChoiceRows({rows,draft,toggle,search}:{rows:PlotField[];draft:Set<string>;toggle:(id:string)=>void;search:boolean}){
  const families=new Map<string,PlotField[]>();
  for(const f of rows){
    const key=f.label.split(' / ')[0];
    const list=families.get(key) ?? [];
    list.push(f);families.set(key,list);
  }
  function option(f:PlotField,short:boolean){
    const parts=f.label.split(' / ');
    const shown=cleanField(short && parts.length>1 ? parts.slice(1).join(' / ') : f.label);
    const source=plotSource(f, rows);
    return <label key={f.id}><input type="checkbox" value={f.id} checked={draft.has(f.id)} onChange={()=>toggle(f.id)}
      aria-label={[cleanField(f.label)+(f.unit?' ('+f.unit+')':''),source].filter(Boolean).join(', ')}/><span>{shown}{f.unit && f.unit!=='1'?' ('+f.unit+')':''}
      {source && <small> ({source})</small>}</span></label>;
  }
  return <>{[...families].map(([name,items])=>items.length>1 ?
    <details key={name} open={search||undefined} className="field-family"><summary>{cleanField(name)} ({items.length})</summary>
      {items.map(f=>option(f,true))}</details> : option(items[0],false))}</>;
}

export function ChartPicker({fields,selected,scope,scans,onApply,loading,error,network,baselines}:{fields:PlotField[];selected:string[];scope:ScanScope|null;scans:ScanScope[];onApply:(ids:string[],scope:ScanScope|null)=>void;loading:boolean;error?:string;network:boolean;baselines:boolean}){
  const [draft,setDraft]=useState(()=>new Set(selected)),[search,setSearch]=useState('');
  const list=useRef<HTMLDivElement>(null);
  const [filter,setFilter]=useState(scope);
  const choices=new Map([...scans,...(filter?[filter]:[])].map(row=>[row.id,row]));
  const extra:PlotField[]=[{id:rulePanel,label:'Граф ограничений',source:'Диагностика',unit:null},
    {id:tablePanel,label:'Таблица условий',source:'Диагностика',unit:null}];
  if(baselines)extra.push({id:baselinePanel,label:'Базы РСДБ',source:'Измерения',unit:null});
  if(network)extra.push({id:networkPanel,label:'Решение сети GDS',source:'Диагностика',unit:null});
  const text=search.trim().toLocaleLowerCase('ru');
  const groups=new Map<string,PlotField[]>();
  const available=[...fields,...extra].filter(f=>!filter || !f.constraint_goals || f.constraint_goals.includes(filter.goal));
  const byId=new Map(available.map(f=>[f.id,f]));
  const ordered=[...draft].flatMap(id=>byId.has(id)?[byId.get(id)!]:[]);
  for(const f of available){
    const group=groupFor(f);
    if(![group,f.source,f.participant_title,f.label,f.unit].join(' ').toLocaleLowerCase('ru').includes(text))continue;
    const items=groups.get(group) ?? [];items.push(f);groups.set(group,items);
  }
  const toggle=(id:string)=>setDraft(prev=>{const next=new Set(prev);if(next.has(id))next.delete(id);else next.add(id);return next;});
  return <section className="chart-picker" aria-label="Выбор данных под расписанием">
    {choices.size>0 && <div className="order-scope"><label>Ограничения<select value={filter?.id ?? ''} onChange={ev=>setFilter(choices.get(ev.target.value) ?? null)}>
      <option value="">Все сканы</option>{[...choices.values()].map(row=><option key={row.id} value={row.id}>{readableName(row.id)}</option>)}
    </select></label>{filter && <span>Остальные данные — все сканы</span>}</div>}
    <input type="search" aria-label="Найти величину" value={search} onChange={e=>{setSearch(e.target.value);list.current?.scrollTo(0,0);}} placeholder="Найти величину"/>
    {loading && <small role="status">Загрузка…</small>}{error && <p role="alert">{error}</p>}
    <div className="chart-checklist" ref={list}>{[...groups].map(([name,rows])=><details className="field-section" key={name} open={!!text||undefined}>
      <summary>{name}</summary><ChoiceRows rows={rows} draft={draft} toggle={toggle} search={!!text}/></details>)}
      {!groups.size&&!loading&&<p>Ничего не найдено</p>}</div>
    {!!ordered.length && <details className="order-review"><summary>Выбрано ({ordered.length})</summary>
      <div className="order-columns">{[true,false].map(local=>{
        const rows=ordered.filter(f=>Boolean(f.constraint_goals || f.id===rulePanel || f.id===tablePanel)===local);
        if(!rows.length)return null;
        return <div key={String(local)}><b>{local?'Ограничения'+(filter?' для '+readableName(filter.id):' всех сканов'):'Вся программа'}</b>
          <ul>{rows.map(f=><li key={f.id}>{[cleanField(f.label),plotSource(f,ordered)].filter(Boolean).join(', ')}{f.unit && f.unit!=='1'?' ('+f.unit+')':''}</li>)}</ul></div>;
      })}</div></details>}
    <button disabled={loading&&!!selected.length} onClick={()=>onApply(ordered.map(f=>f.id),filter)}>Сохранить выбор{ordered.length?' ('+ordered.length+')':''}</button>
  </section>;
}
