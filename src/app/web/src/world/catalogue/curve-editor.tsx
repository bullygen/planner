import {diagnosticText} from '../../../../ide_extension/presentation.cjs';
import {useRef,useState,type PointerEvent} from 'react';
import {curveLimit,curveSource,readCurve,saveCurve,type Point} from './curve.ts';
import {removeSourceRule} from '../goals.ts';
import type {WorldActions} from '../world-tools.tsx';

const left=34,top=12,width=324,height=144;
const limit=(v:number,lo:number,hi:number)=>Math.max(lo,Math.min(hi,v));
const round=(v:number)=>Number(v.toPrecision(6));
const label=(v:number)=>v.toLocaleString('ru-RU',{maximumSignificantDigits:5});

export default function CurveEditor({actions,id}:{actions:WorldActions;id:string}) {
  const world=actions.world;
  if(!world || !(world.data.horizon_s>0))return null;
  const saved=readCurve(world,id);
  const title='Пригодность по времени';
  return <details className="source-form">
    <summary>{title}{saved?' · задана':''}</summary>
    <Curve key={JSON.stringify([id,saved])} actions={actions} id={id} saved={saved}/>
  </details>;
}

function Curve({actions,id,saved}:{actions:WorldActions;id:string;saved:ReturnType<typeof readCurve>}) {
  const world=actions.world!, horizon=world.data.horizon_s as number;
  const initial:Point[]=saved?.points??[[0,.25],[horizon/2,1],[horizon,.25]];
  const [points,setPoints]=useState(initial);
  const [active,setActive]=useState(1);
  const drag=useRef<number|null>(null);
  const x=(t:number)=>left+t*width/horizon, y=(v:number)=>top+height*(1-v);
  const disabled=!actions.editable, last=points.length-1;
  let error='';
  try{
    curveSource(points);
    if(points[last][0]>horizon)error=diagnosticText('1968_UI_CURVE_OUTSIDE_HORIZON: Время начала выходит за пределы опыта.');
  }catch(reason){error=(reason as Error).message;}
  const line=error?'':[[0,points[0][1]],...points,[horizon,points[last][1]]].map(([t,v])=>x(t)+','+y(v)).join(' ');
  function change(index:number,point:Point){
    setPoints(previous=>previous.map((p,i)=>i===index?point:p));
  }
  function insert(point:Point) {
    if(points.length>=curveLimit || points.some(([t])=>t===point[0]))return;
    const index=points.filter(([t])=>t<point[0]).length;
    setPoints([...points.slice(0,index),point,...points.slice(index)]);
    setActive(index);
  }
  function pointer(event:PointerEvent<SVGSVGElement>,down=false) {
    if(disabled || error || !event.isPrimary)return;
    const chart=event.currentTarget, matrix=chart.getScreenCTM();
    if(!matrix)return;
    const pos=new DOMPoint(event.clientX,event.clientY).matrixTransform(matrix.inverse());
    const time=limit(round((pos.x-left)*horizon/width),0,horizon);
    const score=limit(round(1-(pos.y-top)/height),.001,1);
    if(down) {
      if(event.button!==0)return;
      const marker=(event.target as Element).getAttribute('data-point');
      if(marker===null){
        if(pos.x>=left && pos.x<=left+width && pos.y>=top && pos.y<=top+height)insert([time,score]);
        return;
      }
      chart.setPointerCapture(event.pointerId);
      drag.current=Number(marker);
      setActive(drag.current);
    }else if(drag.current!==null && chart.hasPointerCapture(event.pointerId)){
      const i=drag.current;
      const inside=(!i || points[i-1][0]<time) && (i===last || time<points[i+1][0]);
      change(i,[inside?time:points[i][0],score]);
    }
  }
  function middle(){
    let i=1;
    for(let j=2;j<=last;j++)if(points[j][0]-points[j-1][0]>points[i][0]-points[i-1][0])i=j;
    insert([(points[i-1][0]+points[i][0])/2,(points[i-1][1]+points[i][1])/2]);
  }
  const dirty=!saved || JSON.stringify(points)!==JSON.stringify(saved.points);
  return <section className="curve" aria-label="График пригодности">
    <small>Чем ближе к 1, тем лучше время начала. Между точками пригодность меняется по прямой. За крайними точками сохраняется ближайшее значение.</small>
    <svg viewBox="0 0 380 201" role="img" aria-label="Пригодность в зависимости от времени начала"
      onPointerDown={e=>pointer(e,true)} onPointerMove={e=>pointer(e)} onLostPointerCapture={()=>{drag.current=null;}}>
      <rect x={left} y={top} width={width} height={height} fill="#f3f8fc"/>
      {[0,.25,.5,.75,1].map(score=><g key={score}>
        <line x1={left} x2={left+width} y1={y(score)} y2={y(score)} stroke="#b6c8d6"/>
        <text x={left-5} y={y(score)+4} textAnchor="end">{label(score)}</text>
      </g>)}
      {[0,horizon/2,horizon].map(time=><g key={time}>
        <line x1={x(time)} x2={x(time)} y1={top} y2={top+height} stroke="#b6c8d6"/>
        <text x={x(time)} y={top+height+17} textAnchor={time===horizon?'end':time===0?'start':'middle'}>{label(time)}</text>
      </g>)}
      <text x={left+width/2} y={193} textAnchor="middle">Начало наблюдения, с</text>
      {!error && <><polygon points={left+','+y(0)+' '+line+' '+(left+width)+','+y(0)} fill="#107565" fillOpacity=".14"/>
        <polyline points={line} fill="none" stroke="#107565" strokeWidth="2.5"/>
        {points.map(([t,v],i)=><circle key={i} data-point={i} cx={x(t)} cy={y(v)} r={i===active?7:5}
          stroke="#07594c" strokeWidth="2" fill={i===active?'#ffcd70':'white'}>
          <title>{label(t)} с, пригодность {label(v)}</title></circle>)}</>}
    </svg>
    <small>Щёлкните на поле графика, чтобы добавить точку. Перетащите её или введите значения. До {curveLimit} точек.</small>
    <div className="curve-points" role="group" aria-label="Точки графика">
      {points.map((_,i)=><button type="button" key={i} aria-pressed={i===active} aria-label={'Точка '+(i+1)} onClick={()=>setActive(i)}>{i+1}</button>)}
    </div>
    <div className="curve-values" key={active}>
      {['Начало, с','Пригодность'].map((title,i)=><label key={title}>{title}
        <input type="number" step="any" min={0} max={i===0?horizon:1} disabled={disabled}
          value={Number.isFinite(points[active][i])?points[active][i]:''}
          onChange={event=>{const pair:Point=[...points[active]];pair[i]=event.target.valueAsNumber;change(active,pair);}}/>
      </label>)}
    </div>
    {error && <p role="alert">{error}</p>}
    {!disabled && <div className="curve-actions">
      <button disabled={!!error || points.length>=curveLimit} onClick={middle}>Добавить точку</button>
      <button disabled={points.length===2} onClick={()=>{setPoints(points.filter((_,i)=>i!==active));setActive(Math.min(active,last-1));}}>Удалить точку</button>
      <button disabled={!!error || !dirty} onClick={()=>actions.update(saveCurve(world,id,points))}>Применить кривую</button>
      {saved && <button onClick={()=>actions.update(removeSourceRule(world,saved.name))}>Снять кривую</button>}
    </div>}
    <small role="status">{dirty?'После правки примените кривую и сохраните мир.':actions.dirty?'Кривая в черновике мира.':'Кривая сохранена в мире.'}</small>
  </section>;
}
