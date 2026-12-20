import {diagnosticText} from '../../../../ide_extension/presentation.cjs';
import type { Entity } from '../../api.ts';
import type { World } from '../world.ts';

type Items=Record<string,Entity>;
type Row={source_id:string;frame:string;ra_rad:number;dec_rad:number;provenance?:Record<string,unknown>};
type Model=Entity & {snapshot:{domain:string;time_quantum_s:number;config:{sources:Row[]}}};
type Direction={ra:number;dec:number;inputs:string[];fixed:boolean};
const rad=Math.PI/180;

function catalogues(items:Items) {
  const result=new Map<string,Map<string,Row>>();
  for (const [name,item] of Object.entries(items)) {
    const rows=(item as Model).snapshot?.config?.sources;
    if(item.type==='ExperimentIntent' && Array.isArray(rows))
      result.set(name,new Map(rows.filter(r=>r?.frame==='ICRF' && Number.isFinite(r.ra_rad) && Number.isFinite(r.dec_rad)).map(r=>[r.source_id,r])));
  }
  return result;
}

/** One source can be shared by multiple models. Never edit a partial or inconsistent projection. */
export function sourceDirections(world:World,items:Items) {
  const catalog=catalogues(items), result=new Map<string,Direction>(), incomplete=new Set<string>();
  for (const {component_id:id,input_ref:input,object_id:object} of world.data.model_bindings ?? []) {
    if(typeof object!=='string' || !object.startsWith('source:'))continue;
    const row=catalog.get(input)?.get(object.slice(7));
    if(!row){incomplete.add(id);continue;}
    const direction=result.get(id) ?? {ra:row.ra_rad/rad,dec:row.dec_rad/rad,inputs:[] as string[],fixed:false};
    if(direction.ra!==row.ra_rad/rad || direction.dec!==row.dec_rad/rad) incomplete.add(id);
    direction.inputs.push(input);
    direction.fixed ||= !!row.provenance?.science_catalogue;
    result.set(id,direction);
  }
  for(const id of incomplete) result.delete(id);
  return result;
}

function copyInputs(world:World,items:Items,id:string) {
  const direction=sourceDirections(world,items).get(id);
  if(!direction)throw Error(diagnosticText('2166_UI_SOURCE_DIRECTION_MISSING: Для изменения координат откройте все модели источника с одной парой координат ICRF.'));
  if(direction.fixed)throw Error(diagnosticText('2165_UI_SOURCE_DIRECTION_FIXED: Направление закреплено в научном каталоге. Подключите изменённый каталог.'));
  const models:Record<string,Model>=Object.fromEntries(direction.inputs.map(name=>[name,structuredClone(items[name] as Model)]));
  return models;
}

export function directionChange(world:World,items:Items,id:string,ra:number,dec:number) {
  if(!(ra>=0 && ra<360 && dec>=-90 && dec<=90))throw Error(diagnosticText('2164_UI_SOURCE_COORDINATES_INVALID: Прямое восхождение должно быть от 0 до 360° без правой границы, склонение от −90 до 90°.'));
  const models=copyInputs(world,items,id);
  for(const binding of world.data.model_bindings ?? []) {
    if(binding.component_id!==id || !binding.object_id.startsWith('source:'))continue;
    const native=binding.object_id.slice(7);
    const rows=models[binding.input_ref].snapshot.config.sources.filter(row=>row.source_id===native);
    if(rows.length!==1)throw Error(diagnosticText('2167_UI_SOURCE_ID_AMBIGUOUS: Идентификатор источника неоднозначен в модели.'));
    const row=rows[0];
    if(ra!==row.ra_rad/rad)row.ra_rad=ra*rad;
    if(dec!==row.dec_rad/rad)row.dec_rad=dec*rad;
    row.provenance={...row.provenance,coordinates_edited:true};
  }
  return {world,models};
}

export type SkySpec={count:number;seed:number;prefix:string;distribution:'solid'|'coordinates';
  raLow:number;raHigh:number;decLow:number;decHigh:number;exposure?:number};

// Mulberry32: the same 32-bit seed generates the same sequence in every browser.
function random(seed:number) {
  return ()=>{
    seed=(seed+0x6d2b79f5)|0;
    let x=Math.imul(seed^(seed>>>15),1|seed);
    x^=x+Math.imul(x^(x>>>7),61|x);
    return ((x^(x>>>14))>>>0)/4294967296;
  };
}

export function addObservation(world:World,items:Items,target:string,template:string,seconds:number,id:string) {
  const example=world.data.observations.find((r:{id:string})=>r.id===template);
  if (!example || !example.instrument_ids?.length) throw Error(diagnosticText('2076_UI_INSTRUMENT_OBSERVATION_REQUIRED: Выберите наблюдение с установленным прибором.'));
  if(!(seconds>0 && seconds<=world.data.horizon_s))throw Error(diagnosticText('2122_UI_OBSERVATION_DURATION_RANGE: Укажите положительную длительность в пределах времени опыта.'));
  const inputs=new Set((world.data.model_bindings ?? []).filter(b=>b.component_id===target).map(b=>b.input_ref));
  for (const input of inputs){
    const step=(items[input] as Model)?.snapshot?.time_quantum_s;
    if(!(step>0) || Math.abs(seconds/step-Math.round(seconds/step))>1e-8)
      throw Error(diagnosticText('2121_UI_OBSERVATION_DURATION_GRID: Длительность должна быть кратна шагу модели, с — ')+step+'.');
  }
  world.data.observations.push({id,target_id:target,instrument_ids:[...example.instrument_ids],duration_s:seconds});
}

export function generateSources(original:World,items:Items,template:string,spec:SkySpec) {
  const {count,seed,prefix,raLow,raHigh,decLow,decHigh,distribution,exposure}=spec;
  if(!Number.isInteger(count) || count<1 || count>10000 || !Number.isInteger(seed) || seed<0 || seed>=2**32 ||
    !prefix.trim() || !(raLow>=0 && raLow<=360 && raHigh>=0 && raHigh<=360 && decLow>=-90 && decHigh<=90 && decHigh>=decLow))
    throw Error(diagnosticText('2170_UI_SOURCE_SERIES_INVALID: Проверьте число источников (1–10 000), имя серии, начальное число и границы координат.'));
  const models=copyInputs(original,items,template);
  const world=structuredClone(original),draw=random(seed);
  const example=world.data.observations.find((r:{target_id:string})=>r.target_id===template);
  const bindings=world.data.model_bindings!.filter(row=>row.component_id===template && row.object_id.startsWith('source:'));
  const reserved=new Set([...world.data.components,...world.data.observations,...world.data.transfers??[]].map(row=>row.id));
  for(const model of Object.values(models)) for(const row of model.snapshot.config.sources)reserved.add(row.source_id);
  const width=raHigh-raLow+(raHigh<raLow?360:0);
  const low=Math.sin(decLow*rad), high=Math.sin(decHigh*rad);
  const first=prefix.trim()+'-00001';
  for(let i=1;i<=count;i++) {
    const id=prefix.trim()+'-'+String(i).padStart(5,'0'), obs='observe-'+id;
    if(reserved.has(id) || (exposure!==undefined && reserved.has(obs)))throw Error(diagnosticText('2169_UI_SOURCE_SERIES_DUPLICATE: Имя «')+id+'» уже занято. Измените имя серии.');
    const ra_rad=((raLow+draw()*width)%360)*rad;
    const dec_rad=distribution==='solid'?Math.asin(low+draw()*(high-low)):(decLow+draw()*(decHigh-decLow))*rad;
    world.data.components.push({id,title:id,roles:['target'],kind:'sky_source'});
    for(const model of Object.values(models)){
      model.snapshot.config.sources.push({source_id:id,frame:'ICRF',ra_rad,dec_rad,enabled:true,
        mode:'point',priority:1,scientific_value:1,urgency:0,
        provenance:{synthetic:true,seed,distribution,index:i,generator:'mulberry32'}} as Row);
    }
    for(const binding of bindings)world.data.model_bindings!.push({...binding,component_id:id,object_id:'source:'+id});
    if(exposure!==undefined)addObservation(world,models,id,example?.id,exposure,obs);
  }
  const provenance=world.provenance as Record<string,any>|undefined;
  world.provenance={...provenance,source_generations:[...(provenance?.source_generations??[]),{...spec,template,generator:'mulberry32'}]};
  return {world,models,first};
}
