import type {ScanScope} from './calendar-picker.tsx';
import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {ReactFlow, Position, type Node, type Edge} from '@xyflow/react';
import {request} from './api.ts';
import {readableName} from './presentation.ts';

export type SolverOrigin={engine:string|null; version:string|null; methods:string[]; compiled:boolean; candidates_only?:boolean; network_available:boolean; partial:boolean; edited:boolean; empty:unknown;
  learned?:{model_id:string;mode:string|null;fallback:boolean|null;reason:string|null;repair_calls:number|null};
  external?:{module:string;model:string;repaired:boolean;initial_status:string|null;fallback:string|null}};
export const methodNames:Record<string,string>={solve_gds:'сетевой поиск GDS',greedy:'жадный поиск',min_conflicts:'минимизация конфликтов','scipy.optimize.linear_sum_assignment':'линейное назначение SciPy'};
const modelModes:Record<string,string>={neural_proposal_gds_repair:'Предложение Transformer с ремонтом GDS',
  teacher_assist:'Ранжирование планов GDS',neural_guided_search:'Поиск с подсказкой модели'};
type Value={index:number;start_s:number|null;end_s:number|null;mode:number;omitted:boolean;log_suitability:number|null};
type Row={action:number;goal:string;resources:string[];modes:{resource:number;amount:number}[][];size:number;selected:number;partial:boolean;values:Value[]};
type Ref=[number,number];
type Weight={a:Ref;b:Ref;weight:number|null};
type Search={goals:Row[];total_values:number;resources:{index:number;name:string;capacity:number|null}[];
  network:{nodes:{action:number;value:number;bias:number|null}[];edges:Weight[];partial:boolean;unavailable?:string};
  weight_callback:null|{calls?:number;frames?:{call:number;state:number[][];biases:(number|null)[];pairs:Weight[];partial:boolean}[]}};
type GoalInput={goal:string;resources:string[];duration_s:number;windows:[number,number][]};
type Evidence={input_goals:GoalInput[];origin:SolverOrigin;search:Search|null;rules:{name:string;goal:string;source:string;unit:string;value:number|null;limit:number|null;expression:string|null}[];
  violations:{code:string;message:string;activity_ids?:string[];magnitude?:number;unit?:string}[]};
const fmt=(v:number|null|undefined)=>v==null?'не записано':v.toLocaleString('ru-RU',{maximumSignificantDigits:6});
const same=(a:Ref,b:Ref)=>a[0]===b[0] && a[1]===b[1];

export function SlotOrigin({origin,draft}:{origin:SolverOrigin;draft:boolean}){
  const calls=origin.methods.map(m=>methodNames[m] ?? readableName(m)).join(' → ');
  const name=origin.engine==='gds' ? 'GDS' : readableName(origin.engine ?? '','поставщик не записан');
  const display=origin.methods.length===1 && (origin.methods[0]==='solve_gds' && origin.engine==='gds' ||
    origin.methods[0]==='scipy.optimize.linear_sum_assignment') ? calls : [name,calls].filter(Boolean).join(', ');
  return <div className="slot-origin" aria-label="Происхождение расписания">
    <span title={origin.engine ?? undefined}><b>Решатель</b> {origin.edited?'Ручная правка':display}{draft?' (черновик)':''}</span>
    {origin.learned && <span title={origin.learned.mode ?? undefined}>Модель {origin.learned.model_id} · {modelModes[origin.learned.mode ?? ''] ?? origin.learned.mode}
      {origin.learned.fallback===true && ' · возврат к базовому решателю: '+(origin.learned.reason ?? 'причина не записана')}
      {origin.learned.repair_calls!=null && ' · вызовы ремонта: '+origin.learned.repair_calls}</span>}
    {origin.external && <span>Внешняя модель · {origin.external.module} · {origin.external.model}
      {origin.external.fallback && ' · возврат к базовому решателю: '+origin.external.fallback}
      {origin.external.repaired && ' · исходное предложение '+origin.external.initial_status+' · выполнен ремонт'}</span>}
    {origin.compiled && <span>{origin.learned || origin.external || origin.candidates_only?'Варианты стартов':'Старты рассчитаны'} asc-gds {origin.version}{origin.partial?' (часть вариантов)':''}</span>}
    {Boolean(origin.empty) && <span>Допустимых стартов нет</span>}
  </div>;
}

function Diagram({columns}:{columns:string[][]}){
  const nodes:Node[]=[],edges:Edge[]=[];
  const count=Math.max(...columns.map(c=>c.length),1);
  columns.forEach((col,c)=>col.forEach((label,i)=>{
    const id=c+'-'+i;
    nodes.push({id,position:{x:c*230,y:(i+(count-col.length)/2)*66},data:{label},
      sourcePosition:Position.Right,targetPosition:Position.Left,draggable:false});
    if(c===0)edges.push({id:'rule-'+i,source:id,target:'1-0'});
    if(c===2)edges.push({id:'resource-'+i,source:'1-0',target:id});
  }));
  return <div className="csp-diagram" style={{height:Math.max(130,Math.min(360,count*65+25))}}>
    <ReactFlow key={JSON.stringify(columns)} nodes={nodes} edges={edges} fitView fitViewOptions={{padding:.12,maxZoom:1}}
      nodesConnectable={false} elementsSelectable={false} minZoom={.15} maxZoom={2} proOptions={{hideAttribution:false}}/>
  </div>;
}

function EvidenceView({e,selected,rulesVisible,table,network,fixed}:{e:Evidence;selected:string;rulesVisible:boolean;table:boolean;network:boolean;fixed?:ScanScope|null}){
  const [pick,setPick]=useState(''),[value,setValue]=useState('');
  const s=e.search;
  const choices=(network?s?.goals ?? []:e.input_goals.length?e.input_goals:s?.goals ?? []).map(g=>g.goal);
  const goal=choices.includes(pick||selected)?(pick||selected):choices[0];
  const input=e.input_goals.find(g=>g.goal===goal),row=s?.goals.find(g=>g.goal===goal);
  if(!goal)return <p>У результата нет записанных целей.</p>;
  const rules=e.rules.filter(r=>r.goal===goal||r.goal==='*');
  const chosen=row?.values.find(v=>v.index===row.selected);
  const nodes=s?.network?.nodes.filter(n=>n.action===row?.action) ?? [];
  const neuron=nodes.find(n=>value!=='' && n.value===Number(value)) ?? nodes.find(n=>n.value===row?.selected) ?? nodes[0];
  const ref:Ref=[row?.action ?? -1,neuron?.value ?? -1];
  const connections=s?.network?.edges.filter(w=>same(ref,w.a)||same(ref,w.b)) ?? [];
  const place=(a:number,v:number)=>{
    const g=s?.goals.find(r=>r.action===a), pos=g?.values.find(n=>n.index===v);
    return readableName(g?.goal ?? 'Цель')+' ('+(pos?.omitted?'пропуск':fmt(pos?.start_s)+' с')+')';
  };
  const variables=[...new Set([...(input?.windows.length?['Окно цели']:[]),...rules.map(r=>readableName(r.name).replaceAll(' · ', ', '))])];
  const resources=input?.resources ?? row?.resources ?? [];
  const loads=chosen && !chosen.omitted?row?.modes[chosen.mode] ?? []:[];
  return <section aria-label="Устройство задачи CSP">
    {fixed?<p className="scope-title">Ограничения для <b>{readableName(fixed.id)}</b></p>:
      <label>{network?'Цель сети':'Цель'}<select value={goal} onChange={ev=>{setPick(ev.target.value);setValue('');}}>
        {choices.map(name=><option key={name} value={name}>{readableName(name)}</option>)}</select></label>}
    {rulesVisible && <section aria-label="Граф ограничений"><h4>Граф ограничений</h4>
      <Diagram columns={[variables.slice(0,8),[readableName(goal)],resources.slice(0,8).map(r=>readableName(r,'Ресурс'))]}/>
      {(variables.length>8 || resources.length>8) && <small>Показаны первые восемь связей каждой группы.</small>}
    </section>}
    {table && <section aria-label="Таблица условий"><h4>Таблица условий</h4>
      <table><thead><tr><th>Условие</th><th>Как задано</th><th>Значение в плане</th></tr></thead><tbody>
        {input && <tr><td>Длительность</td><td>Цель</td><td>{fmt(input.duration_s)} с</td></tr>}
        {input?.windows.map(([a,b],i)=><tr key={'window'+i}><td>Окно цели</td><td>Интервал</td><td>{fmt(a)}–{fmt(b)} с</td></tr>)}
        {rules.map((r,i)=><tr key={'rule'+i}><td>{readableName(r.name).replaceAll(' · ',', ')}</td>
          <td>{r.expression || (r.limit!=null?'≥ '+fmt(r.limit)+' '+r.unit:r.source==='slot_weight'?'Веса стартов':r.source==='configuration'?'Настройка':'Функция')}</td>
          <td>{r.value!=null?fmt(r.value)+(r.unit&&r.unit!=='1'?' '+r.unit:''):'—'}</td></tr>)}
        {loads.map((d,i)=>{const resource=s?.resources.find(r=>r.index===d.resource);return resource && <tr key={'load'+i}><td>{readableName(resource.name)}</td><td>Ёмкость {fmt(resource.capacity)}</td><td>{fmt(d.amount)}</td></tr>;})}
      </tbody></table>
      {e.violations.filter(v=>v.activity_ids?.includes(goal)).map((v,i)=><p key={i}>{v.message}</p>)}
    </section>}
    {network && s && row && <section aria-label="Сеть и веса"><h4>Сеть и веса</h4>
      <table className="network-overview" aria-label="Варианты всей программы"><thead><tr><th>Скан</th><th>Старт варианта, с</th></tr></thead>
        <tbody>{s.goals.filter(g=>s.network.nodes.some(n=>n.action===g.action)).map(g=><tr key={g.action}><th>{readableName(g.goal)}</th><td>
          {s.network.nodes.filter(n=>n.action===g.action).map(n=>{const pos=g.values.find(v=>v.index===n.value);
            return <button key={n.value} className={g.selected===n.value?'assigned':''} aria-pressed={row.action===g.action && neuron?.value===n.value}
              title={g.selected===n.value?'Выбран решателем':'Вариант'} onClick={()=>{setPick(g.goal);setValue(String(n.value));}}>
              {pos?.omitted?'пропуск':fmt(pos?.start_s)}</button>;})}</td></tr>)}</tbody></table>
      {neuron ? <><label>Вариант сети<select value={neuron.value} onChange={ev=>setValue(ev.target.value)}>
        {nodes.map(n=><option key={n.value} value={n.value}>{place(n.action,n.value)}{n.value===row.selected?' — выбран':''}</option>)}</select></label>
        <p>Смещение {fmt(neuron.bias)}. Показано связей в статической сети — {connections.length}.</p>
        <small>Публичный API GDS возвращает смещение варианта и общий вес пары. В этом снимке нет разложения веса по исходным ограничениям.</small>
        {connections.length>0 && <Diagram columns={[[],[place(...ref)],connections.slice(0,8).map(w=>place(...(same(w.a,ref)?w.b:w.a))+' — '+fmt(w.weight))]}/>}
        {s.network.partial && <small>Показано {s.network.nodes.length} из {s.total_values} вариантов.</small>}</>:<p>Для этой цели нет снимка сети.</p>}
      {!!s.weight_callback?.frames?.length && <details><summary>Изменения весов</summary>
        {s.weight_callback.frames.map(f=><p key={f.call}>Вызов {f.call}, активные варианты {f.state[row.action]?.flatMap((on,i)=>on?[i]:[]).join(', ')||'отсутствуют'}.
          Поправка {neuron?fmt(f.biases[s.goals.slice(0,row.action).reduce((n,g)=>n+g.size,0)+neuron.value]):'не записана'}.</p>)}</details>}
    </section>}
  </section>;
}

export function SolverInspector({address,step,variant,selected,rules,table,network,scope}:{address:string;step:string|null;variant?:string;selected:string;rules:boolean;table:boolean;network:boolean;scope:ScanScope|null}){
  const params=new URLSearchParams();if(step!==null)params.set('step',step);if(variant!==undefined)params.set('variant',variant);
  params.set('section',(rules||table) && network ? 'both' : network ? 'network' : 'rules');
  if((rules||table)&&scope)params.set('constraint_goal',scope.goal);
  const url=address+'/solver?'+params;
  const query=useQuery({queryKey:['calendar-solver',url],staleTime:Infinity,queryFn:()=>request<Evidence>(url)});
  return <section className="solver-inspector" aria-label="Диагностика решателя">
    {query.data?<>
      {(rules||table)&&<EvidenceView key={'conditions'+(scope?.id??selected)} e={query.data} selected={scope?.goal??selected} fixed={scope} rulesVisible={rules} table={table} network={false}/>}
      {network&&<EvidenceView key="network" e={query.data} selected={selected} rulesVisible={false} table={false} network/>}
    </>:<p>{query.error?String(query.error):'Загрузка…'}</p>}
  </section>;
}
