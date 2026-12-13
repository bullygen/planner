import {distinctTitles, readableName} from '../presentation.ts';

// Intervals are half-open. Adjacent actions may share a lane, intersecting drafts need separate lanes.
type Interval = {start_s:number;duration_s:number};
type Action = Interval & {id:string;resources:string[];mode?:string;role?:string;motion?:boolean};
type Entry = {id:string;interval:Interval;motion:boolean;mode?:string};
const driveModes = new Set(['mount_acquire','mount_track','track','slew','settle','hold','scan_motion','stabilize','stop','dump']);
const laneNames = {attitude:'Ориентация',drive:'Привод',transmit:'Передача (TX)',receive:'Приём (RX)',action:'Действия'};

export function dragInterval(before:Interval,left:number,right:number,step:number):Interval {
  const snap=(time:number)=>Number((Math.round(time/step)*step).toPrecision(14));
  const moved=Math.abs(right-left-before.duration_s)<1e-8;
  return {start_s:Math.max(0,snap(left)),duration_s:moved?before.duration_s:Math.max(step,snap(right-left))};
}

function simultaneousMotion(entries:Entry[]) {
  let actionEnd = -Infinity, motionEnd = -Infinity;
  for (const {interval, motion} of entries) {
    const end = interval.start_s + interval.duration_s;
    if (interval.start_s < (motion ? actionEnd : motionEnd)) return true;
    if (motion) motionEnd = Math.max(motionEnd, end);
    else actionEnd = Math.max(actionEnd, end);
  }
  return false;
}

export function calendarLanes(actions:Action[], edits:Record<string,Interval>, overview:boolean,
  hidden:ReadonlySet<string>=new Set(), labels:Record<string,string>={}) {
  const ids = (resources:string[]) => resources.length ? [...new Set(resources)] : ['Без ресурса'];
  const rows:string[] = overview ? ['Обзор'] : [];
  const motionRows = new Set<number>();
  const contactLabels = new Map<number,string>();
  const assigned = new Map<string,Map<string,number>>();
  const byResource = new Map<string,Entry[]>();
  const tracks = new Map<string,string>();
  for (const action of actions) for (const resource of ids(action.resources)) {
    // A contact can share its action id and actor with the antenna drive.
    const motion=action.motion===true || driveModes.has(action.mode ?? '');
    const kind=motion ? (action.role==='spacecraft' ? 'attitude' : 'drive') : action.mode==='transmit' || action.mode==='receive' ? action.mode : 'action';
    const key=kind+':'+resource;
    if (!tracks.has(key)) tracks.set(key,laneNames[kind]+', '+readableName(labels[resource] ?? resource,'Участник'));
    if (hidden.has(key)) continue;
    const entries = byResource.get(resource) ?? [];
    entries.push({id:action.id, interval:edits[action.id] ?? action, mode:action.mode,motion});
    byResource.set(resource, entries);
  }
  for (const [resource,entries] of byResource) {
    const indices = new Map<string,number>();
    assigned.set(resource,indices);
    entries.sort((a,b)=>a.interval.start_s-b.interval.start_s || a.id.localeCompare(b.id));
    const split = simultaneousMotion(entries);
    const bands = split ? [entries.filter(e=>!e.motion), entries.filter(e=>e.motion)] : [entries];
    for (const [band,parts] of bands.entries()) {
      const base = rows.length, ends:number[] = [];
      const modes = new Map<number,Set<string>>();
      for (const {id,interval,mode} of parts) {
        let lane = ends.findIndex(end=>end<=interval.start_s);
        if (lane < 0) lane = ends.length;
        indices.set(id,base+lane);
        ends[lane] = interval.start_s+interval.duration_s;
        if (band===0) {
          const used = modes.get(lane) ?? new Set<string>();
          used.add(mode ?? '');
          modes.set(lane,used);
        }
      }
      for (let i=0;i<Math.max(1,ends.length);i++) {
        if (split && band===1) motionRows.add(rows.length);
        const used = modes.get(i);
        if (used?.size===1 && used.has('transmit')) contactLabels.set(rows.length,laneNames.transmit);
        if (used?.size===1 && used.has('receive')) contactLabels.set(rows.length,laneNames.receive);
        rows.push(resource);
      }
    }
  }
  const choices=distinctTitles([...tracks].sort(([a],[b])=>a.localeCompare(b)).map(([id,title])=>({id,title})), 'Дорожка');
  return {rows,assigned,motionRows,contactLabels,choices};
}

export type Activity = {actor:string;mode:string;role:string;basis:string};
export type DriveInterval = {action_id:string;actor:string;mode:string;basis:string;target:string;start_s:number;duration_s:number;scan_start_s:number};

export const activityStyles:Record<string,{label:string;short:string;color:string}>={
  block:{label:'Блок расписания',short:'Блок',color:'#54468a'},
  hold:{label:'Удержание ориентации КА (lock)',short:'lock',color:'#365f91'},
  track:{label:'Ведение антенной (lock)',short:'lock',color:'#287a69'},
  slew:{label:'Поворот (slew)',short:'slew',color:'#76569a'},
  scan_motion:{label:'Сканирование платформой',short:'scan',color:'#3f7184'},
  stop:{label:'Гашение вращения (stop)',short:'stop',color:'#676975'},
  dump:{label:'Разгрузка маховиков (dump)',short:'dump',color:'#b04f32'},
  stabilize:{label:'Стабилизация КА',short:'стаб.',color:'#6b7651'},
  settle:{label:'Успокоение антенны',short:'уст.',color:'#87745d'},
  mount_acquire:{label:'Наведение передающей антенны',short:'навед.',color:'#a24d38'},
  mount_track:{label:'Сопровождение станции передатчиком',short:'сопров.',color:'#517956'},
  transmit:{label:'Передача данных',short:'TX',color:'#82633c'},
  receive:{label:'Приём данных',short:'RX',color:'#147967'},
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
  const label=readableName(mode,'Операция');
  return {label,short:label,color:'hsl('+hue+', 42%, 39%)'};
}
export function actionTitles(actions: (Interval & {id:string;activities?:Activity[];kind?:string;target?:string|null;block_id?:string|null})[], edits:Record<string,Interval>) {
  return distinctTitles(actions.map(({id,activities,start_s,kind,target,block_id}) => {
    const mode = kind === 'point' ? activities?.find(part=>part.role==='instrument')?.mode
      : activities?.length === 1 && driveModes.has(activities[0].mode) ? activities[0].mode : null;
    const time = (edits[id]?.start_s ?? start_s).toLocaleString('ru-RU',{maximumFractionDigits:6});
    if (kind==='block') return {id,title:time+' с, блок «'+readableName(target,'Сеанс')+'»'};
    if (block_id) return {id,title:time+' с, действие блока'};
    const title = mode ? time+' с, '+activityStyle(mode).label : readableName(id,time+' с, действие');
    return {id,title};
  }), 'Действие');
}

export const basisLabels:Record<string,string> = {
  declared_mode:'Операция объявлена моделью', plan:'Программа L2', executed_action:'Действие подтверждено L3',
  geometric_track:'Запланировано, модель привода станции не подключена',
  mount_trace:'Кинематика антенны в системе корпуса по эфемериде SOAP', native_drive_trace:'Исполнение наземного привода L3',
  drive_trace:'Трасса привода в расписании L2',draft:'Черновик',
};
