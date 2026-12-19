import {distinctTitles, readableName} from '../presentation.ts';

// Intervals are half-open. Adjacent actions may share a lane, intersecting drafts need separate lanes.
type Interval = {start_s:number;duration_s:number};
export type LaneAction = Interval & {id:string;resources:string[];kind:string;activities?:Activity[];target_label?:string;
  request_id?:string|null;session_number?:number|null;target:string|null;goal:string;start_utc:string;locked:boolean;block_id?:string|null};
export type PickedActivity = Interval & {parent:string; actor:string; mode:string; basis:string; target:string; derived:boolean};
type Bar = {key:string;activity:PickedActivity;action?:LaneAction;start:number;duration:number;motion:boolean;draft:boolean;y:number};
type Row = {actor:string;bars:Bar[];drive:boolean;contact?:string};
const driveModes = new Set(['mount_acquire','mount_track','track','slew','settle','hold','scan_motion','stabilize','stop','dump']);
const laneNames = {attitude:'Ориентация',drive:'Привод',transmit:'Передача (TX)',receive:'Приём (RX)',action:'Действия'};

export function dragInterval(before:Interval,left:number,right:number,step:number):Interval {
  const snap=(time:number)=>Number((Math.round(time/step)*step).toPrecision(14));
  const moved=Math.abs(right-left-before.duration_s)<1e-8;
  return {start_s:Math.max(0,snap(left)),duration_s:moved?before.duration_s:Math.max(step,snap(right-left))};
}

function simultaneousMotion(entries:Bar[]) {
  let actionEnd = -Infinity, motionEnd = -Infinity;
  for (const {start,duration,motion} of entries) {
    if (start < (motion ? actionEnd : motionEnd)) return true;
    if (motion) motionEnd = Math.max(motionEnd, start+duration);
    else actionEnd = Math.max(actionEnd, start+duration);
  }
  return false;
}

export function calendarLanes(actions:LaneAction[], edits:Record<string,Interval>, overview:boolean,
  hidden:ReadonlySet<string>=new Set(), labels:Record<string,string>={}, drives:DriveInterval[]=[]) {
  const rows:Row[] = overview ? [{actor:'Обзор',bars:[],drive:false}] : [];
  const bars:Bar[] = [];
  const byResource = new Map<string,Bar[]>();
  const tracks = new Map<string,string>();
  function add(key:string, activity:PickedActivity, action?:LaneAction, role?:string) {
    const {actor,mode,start_s:start,duration_s:duration,derived}=activity;
    const motion=derived || driveModes.has(mode);
    const kind=motion ? (role==='spacecraft' ? 'attitude' : 'drive') : mode==='transmit' || mode==='receive' ? mode : 'action';
    const track=kind+':'+actor;
    if (!tracks.has(track)) tracks.set(track,laneNames[kind]+', '+readableName(labels[actor] ?? actor,'Участник'));
    if (hidden.has(track)) return;
    const bar={key,activity,action,start,duration,motion,draft:!!action && !!edits[action.id],y:-1};
    bars.push(bar);
    if (!byResource.has(actor)) byResource.set(actor,[]);
    byResource.get(actor)!.push(bar);
  }
  const unchanged = new Set<string>();
  for (const action of actions) {
    const {id,resources}=action, edit=edits[id], {start_s,duration_s}=edit ?? action;
    if (edit && start_s===action.start_s && duration_s===action.duration_s) unchanged.add(id);
    const label=readableName(action.target_label ?? action.target ?? action.goal,'Цель');
    const target=action.request_id ? [
      !edit && action.session_number ? 'Сеанс '+action.session_number : '',
      'задание '+action.request_id, 'источник '+label,
    ].filter(Boolean).join(', ') : label;
    const parts=action.activities ?? (resources.length ? resources : ['Без ресурса'])
      .map(actor=>({actor,mode:action.kind,role:'resource',basis:'plan'}));
    for (const [i,{actor,mode,basis,role}] of parts.entries())
      add('action:'+i+':'+id,{start_s,duration_s,parent:id,actor,mode,basis:edit?'draft':basis,target,derived:false},action,role);
  }
  // A measured drive trace cannot follow a moved scan.
  let index=0;
  for (const {action_id:parent,actor,mode,basis,target,start_s,duration_s} of drives) {
    if (edits[parent] && !unchanged.has(parent)) continue;
    add('drive:'+index++,{parent,actor,mode,basis,target:readableName(target,'Цель'),start_s,duration_s,derived:true});
  }
  for (const [actor,entries] of byResource) {
    entries.sort((a,b)=>a.start-b.start || a.key.localeCompare(b.key));
    const bands=simultaneousMotion(entries) ? [entries.filter(e=>!e.motion), entries.filter(e=>e.motion)] : [entries];
    for (const [band,parts] of bands.entries()) {
      const base = rows.length, ends:number[] = [];
      for (const bar of parts) {
        let lane = ends.findIndex(end=>end<=bar.start);
        if (lane < 0) {
          lane = ends.length;
          rows.push({actor,bars:[],drive:band===1});
        }
        ends[lane] = bar.start+bar.duration;
        bar.y=base+lane;
        rows[bar.y].bars.push(bar);
      }
    }
  }
  for (const row of rows) {
    const mode=row.bars[0]?.activity.mode;
    if ((mode==='transmit' || mode==='receive') && row.bars.every(b=>b.activity.mode===mode)) row.contact=laneNames[mode];
  }
  const choices=distinctTitles([...tracks].sort(([a],[b])=>a.localeCompare(b)).map(([id,title])=>({id,title})), 'Дорожка');
  return {rows,bars,resourceRows:byResource.size+Number(overview),choices};
}

export type Activity = {actor:string;mode:string;role:string;basis:string};
export type DriveInterval = {action_id:string;actor:string;mode:string;basis:string;target:string;start_s:number;duration_s:number;scan_start_s:number};

export const activityStyles:Record<string,{label:string;short:string;color:string}>={
  block:{label:'Блок расписания',short:'Блок',color:'#54468a'},
  hold:{label:'Удержание ориентации КА',short:'Удерж.',color:'#365f91'},
  track:{label:'Ведение антенной',short:'Вед.',color:'#287a69'},
  slew:{label:'Поворот',short:'Пов.',color:'#76569a'},
  scan_motion:{label:'Сканирование платформой',short:'Скан.',color:'#3f7184'},
  stop:{label:'Гашение вращения',short:'Гаш.',color:'#676975'},
  dump:{label:'Разгрузка маховиков',short:'Разгр.',color:'#b04f32'},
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
