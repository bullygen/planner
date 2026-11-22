// Intervals are half-open. Adjacent actions may share a lane, intersecting drafts need separate lanes.
type Interval = {start_s:number;duration_s:number};
type Action = Interval & {id:string;resources:string[]};
export function calendarLanes(actions:Action[], domains:{resources:string[]}[], edits:Record<string,Interval>, overview:boolean) {
  const ids = (resources:string[]) => resources.length ? [...new Set(resources)] : ['Без ресурса'];
  const rows:string[] = overview ? ['Обзор'] : [];
  const first=new Map<string,number>(), assigned=new Map<string,Map<string,number>>();
  const byResource = new Map<string, {id:string; interval:Interval}[]>();
  for(const action of actions) for(const key of ids(action.resources)){
    const entries=byResource.get(key) ?? [];
    entries.push({id:action.id,interval:edits[action.id] ?? action});
    byResource.set(key,entries);
  }
  for(const domain of domains) for(const key of ids(domain.resources)) if(!byResource.has(key))byResource.set(key,[]);
  for(const [key,entries] of byResource){
    const ends:number[]=[], indices=new Map<string,number>(), base=rows.length;
    first.set(key,base);assigned.set(key,indices);
    entries.sort((a,b)=>a.interval.start_s-b.interval.start_s || a.id.localeCompare(b.id));
    for(const {id,interval} of entries){
      let lane=ends.findIndex(end=>end<=interval.start_s);
      if(lane<0)lane=ends.length;
      ends[lane]=interval.start_s+interval.duration_s;
      indices.set(id,base+lane);
    }
    for(let i=0;i<Math.max(1,ends.length);i++)rows.push(key);
  }
  return {rows,first,assigned};
}

export type Activity = {actor:string;mode:string;role:string;basis:string};
export type DriveInterval = {action_id:string;actor:string;mode:string;basis:string;target:string;start_s:number;duration_s:number;scan_start_s:number};

export const activityStyles:Record<string,{label:string;short:string;color:string}>={
  hold:{label:'Удержание ориентации КА (lock)',short:'lock',color:'#365f91'},
  track:{label:'Ведение антенной (lock)',short:'lock',color:'#287a69'},
  slew:{label:'Поворот (slew)',short:'slew',color:'#76569a'},
  scan_motion:{label:'Сканирование платформой',short:'scan',color:'#3f7184'},
  stop:{label:'Гашение вращения (stop)',short:'stop',color:'#676975'},
  dump:{label:'Разгрузка маховиков (dump)',short:'dump',color:'#b04f32'},
  stabilize:{label:'Стабилизация КА',short:'стаб.',color:'#6b7651'},
  settle:{label:'Успокоение антенны',short:'уст.',color:'#87745d'},
  expose:{label:'Экспозиция',short:'EXP',color:'#147eaa'},
  on_source:{label:'Экспозиция источника (ON)',short:'ON',color:'#147eaa'},
  reference:{label:'Опорная экспозиция (OFF)',short:'OFF',color:'#aa7730'},
  calibrate:{label:'Калибровочная экспозиция',short:'CAL',color:'#a45b85'},
  support:{label:'Обеспечение наблюдения',short:'обесп.',color:'#637385'},
  service_scan:{label:'Подготовка',short:'подг.',color:'#716589'},
};
export function activityStyle(mode:string){
  if(Object.hasOwn(activityStyles,mode))return activityStyles[mode];
  const hue=Array.from(mode).reduce((n,c)=>(31*n+c.codePointAt(0)!)>>>0,0)%360;
  return {label:mode,short:mode,color:'hsl('+hue+', 42%, 39%)'};
}
export const basisLabels:Record<string,string> = {
  declared_mode:'Операция объявлена моделью', plan:'Программа L2', executed_action:'Действие подтверждено L3',
  geometric_track:'Запланировано · модель привода станции не подключена',
  drive_trace:'Трасса привода в расписании L2',draft:'Черновик',
};
