import {diagnosticText} from '../../../../ide_extension/presentation.cjs';
import {addSourceRule,sourceLinks} from '../goals.ts';
import type {World} from '../world.ts';

// Nine clipped ramps fit the 256-node expression grammar even with negative increments.
export const curveLimit=10;
export type Point=[number,number];

export function curveSource(points:Point[]) {
  if(!Array.isArray(points) || points.length<2 || points.length>curveLimit)
    throw Error(diagnosticText('1969_UI_CURVE_POINT_COUNT: Для графика нужно от 2 до ')+curveLimit+' точек.');
  let source=String(points[0][1]);
  for (const [i,[start,score]] of points.entries()) {
    if(!Number.isFinite(score) || score<=0 || score>1)throw Error(diagnosticText('1970_UI_CURVE_SCORE_RANGE: Пригодность должна быть больше 0 и не больше 1.'));
    if(!Number.isFinite(start) || start<0 || (i && start<=points[i-1][0]))
      throw Error(diagnosticText('1971_UI_CURVE_TIME_ORDER: Время начала должно возрастать от точки к точке.'));
    if(!i)continue;
    const [previous,value]=points[i-1];
    // Before the segment its contribution is zero. After it the full increment is retained.
    source+=' + ('+(score-value)+') * min(1, max(0, (start - '+previous+') / '+(start-previous)+'))';
  }
  return 'min(1, max('+Math.min(...points.map(p=>p[1]))+', '+source+'))';
}

export function readCurve(world:World,id:string):{name:string;points:Point[]}|undefined {
  for(const link of sourceLinks(world)){
    if(link.source!==id || link.section!=='constraints')continue;
    const rule=link.inactive??world.data.constraints?.find((r:{name:string})=>r.name===link.name);
    const points=rule?.provenance?.start_curve;
    if(!points || rule.kind!=='soft' || rule.expression?.kind!=='suitability')continue;
    // A formula edited independently in Python or a form remains an ordinary preference.
    try{
      if(rule.expression.source===curveSource(points)) return {name:link.name,points};
    }catch{continue;}
  }
}

export function saveCurve(world:World,id:string,points:Point[]) {
  const source=curveSource(points);
  if(points.at(-1)![0]>world.data.horizon_s)throw Error(diagnosticText('1968_UI_CURVE_OUTSIDE_HORIZON: Укажите время в пределах опыта.'));
  const saved=readCurve(world,id);
  if(saved){
    const draft=structuredClone(world);
    const link=sourceLinks(draft).find(row=>row.name===saved.name)!;
    const rule=link.inactive??draft.data.constraints.find((r:{name:string})=>r.name===saved.name);
    rule.provenance.start_curve=structuredClone(points);
    rule.expression.source=source;
    rule.approval_state='draft';
    return draft;
  }
  const names=new Set([...world.data.constraints??[],...world.data.state_conditions??[],...sourceLinks(world)].map(row=>row.name));
  const title='Пригодность '+id;
  let name=title;
  for(let n=2;names.has(name);n++)name=title+' '+n;
  return addSourceRule(world,id,'constraints',{name,kind:'soft',units:{start:'s',suitability:'1'},
    provenance:{start_curve:points},expression:{kind:'suitability',source}});
}
