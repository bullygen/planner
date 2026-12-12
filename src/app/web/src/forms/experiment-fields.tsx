import {useState} from 'react';
import {inputContract} from './input-contracts.ts';
import type {Path} from './input-contracts.ts';

type Parameter = {label:string; path:Path; options?:string[]; surface?:string};
type Section = {title:string; fields:Parameter[]};

function parameters(data:Record<string,any>):Section[] {
  const config=data.scenario?.config ?? {}, base=['scenario','config'];
  const sections:Section[]=[];
  const radio=config.science?.radiometer;
  if (radio) {
    const ids=new Map(Object.values(radio.receivers ?? {}).flatMap((receiver:any)=>Object.entries(receiver).map(([role,ref])=>[ref,role] as const)));
    const titles:Record<string,string>={sefd:'SEFD',bandwidth:'Полоса приёма',polarizations:'Число поляризаций',efficiency:'Эффективность'};
    const root=[...base,'science','radiometer'];
    const fields:Parameter[]=[];
    for (const [i,p] of (radio.parameter_registry?.parameters ?? []).entries()) {
      if (ids.has(p.parameter_id) && p.source_kind!=='unknown')
        fields.push({label:(titles[ids.get(p.parameter_id)!] ?? p.label)+' ('+p.unit+')',path:[...root,'parameter_registry','parameters',i,'value']});
    }
    for (const [i,pair] of (radio.on_off_pairs ?? []).entries()) {
      const idsOfGoals=Object.entries(data.goals?.items ?? {}).filter(([id,row])=>{
        const goal=row as {kind?:string;parameters?:{bands?:string[]}};
        return id!==pair.on_goal && goal.kind==='point' && (!goal.parameters?.bands || goal.parameters.bands.includes(pair.band));
      }).map(([id])=>id);
      fields.push({label:'Опорный скан для '+pair.on_goal,path:[...root,'on_off_pairs',i,'off_goal'],options:idsOfGoals});
    }
    if (fields.length) sections.push({title:'Радиометрия',fields});
  }
  for (const [i,station] of (config.stations ?? []).entries()) {
    const path=[...base,'stations',i], fields:Parameter[]=[];
    if (Array.isArray(station.ecef_m)) ['X','Y','Z'].forEach((axis,j)=>fields.push({label:axis+' (ECEF, м)',path:[...path,'ecef_m',j]}));
    for (const [key,label] of [['random_walk_s2_per_s','Случайное блуждание часов (с²/с)'],['integrated_walk_s2_per_s3','Интегрированное блуждание (с²/с³)']])
      if (typeof station.clock_noise?.[key]==='number') fields.push({label,path:[...path,'clock_noise',key]});
    if (fields.length) sections.push({title:'Станция '+station.station_id,fields});
  }
  const surfaces:Parameter[]=[];
  for (const group of ['polygons','solar_panels']) {
    const rows=config.soap_payload?.geometry?.[group]?.parameters;
    if (!Array.isArray(rows)) continue;
    rows.forEach((row,i)=>{
      const surface=(group==='polygons'?'Грань ':'Панель ')+(i+1), prefix=surface+', ';
      const path=[...base,'soap_payload','geometry',group,'parameters',i];
      if (Array.isArray(row.position)) ['X','Y','Z'].forEach((axis,j)=>surfaces.push({surface,label:prefix+axis+' (м)',path:[...path,'position',j]}));
      for (const [key,label] of [['area','площадь (м²)'],['reflectivity','доля отражения'],['specularity','зеркальная доля']])
        if (typeof row[key]==='number') surfaces.push({surface,label:prefix+label,path:[...path,key]});
    });
  }
  if (surfaces.length) sections.push({title:'Геометрия SOAP',fields:surfaces});
  const screen=data.provenance?.screen;
  if (typeof screen?.width_m==='number' && typeof screen.height_m==='number') {
    sections.push({title:'Размеры секций экрана',fields:[
      {label:'Ширина секции (м)',path:['provenance','screen','width_m']},
      {label:'Высота секции (м)',path:['provenance','screen','height_m']},
    ]});
  }
  for(const [name,goal] of Object.entries(data.goals?.items??{}) as [string,{duration_s:number}][]){
    if(typeof goal.duration_s==='number')sections.push({title:'Скан '+name,fields:[
      {label:'Экспозиция, с',path:['goals','items',name,'duration_s']}]});
  }
  return sections;
}

export default function ExperimentFields({data,disabled,onChange}:{data:Record<string,any>; disabled:boolean; onChange:(value:Record<string,any>)=>void}) {
  const [selected,setSelected]=useState(''), [surface,setSurface]=useState('');
  const sections=parameters(data);
  const section=sections.find(row=>row.title===selected) ?? sections[0];
  if (!section) return null;
  const names=[...new Set(section.fields.flatMap(f=>f.surface?[f.surface]:[]))];
  const current=names.includes(surface)?surface:names[0];
  return <section><label>Параметры модели<select value={section.title} onChange={event=>setSelected(event.target.value)}>
    {sections.map(row=><option key={row.title}>{row.title}</option>)}</select></label>
    {!!names.length && <label>Поверхность<select value={current} onChange={event=>setSurface(event.target.value)}>{names.map(n=><option key={n}>{n}</option>)}</select></label>}
    {section.fields.filter(field=>!field.surface || field.surface===current).map(field=>{
      const value=inputContract.read(data,field.path);
      const change=(next:unknown)=>onChange(inputContract.replace(data,field.path,next));
      return <label key={JSON.stringify(field.path)}>{field.label}{field.options
        ? <select data-model-path={JSON.stringify(field.path)} disabled={disabled} value={value} onChange={event=>change(event.target.value)}>{[...new Set([value,...field.options])].map(id=><option key={id}>{id}</option>)}</select>
        : <input data-model-path={JSON.stringify(field.path)} type="number" step="any" disabled={disabled} value={value ?? ''} onChange={event=>change(event.target.value===''?null:event.target.valueAsNumber)} />}</label>;
    })}</section>;
}
