import { useEffect, useMemo, useRef, useState } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';
import type { Annotations, Data, Layout, LayoutAxis, PlotlyHTMLElement, PlotRelayoutEvent, Shape } from 'plotly.js';
import { request } from './api.ts';
import { plotEngine } from './plot-engine.ts';
import { readableName } from './presentation.ts';

export type Interval = {start_s:number; duration_s:number};
export type CalendarAction = Interval & {id:string; goal:string; target:string|null; kind:string; resources:string[]; locked:boolean; windows:number[][]};
export type DensityBin = {start_s:number; end_s:number; actions:number};
export type AxisTicks = {range:[number,number]; values:number[]; labels:string[]; note:string; offset:number; power:number};
type Range = [number,number];
type Field = {id:string; label:string; unit:string|null; source:string};
type Group = {label:string; points:[number,number|null][]};
type SeriesPage = {groups:Group[]; axis:AxisTicks|null; next_offset:number|null; partial?:boolean};
type Curve = {field:Field; groups:Group[]; axis:AxisTicks|null};
type EditableShape = Partial<Shape> & {editable:boolean};
type Props = {
  address:string; step:string|null; variant?:string; showCharts:boolean; epoch:string; zone:string;
  actions:CalendarAction[]; density:DensityBin[]; edits:Record<string,Interval>; selected:string;
  range:Range; ticks:AxisTicks; clockTicks:number[]; horizon:number; cursor:number|null; editable:boolean;
  onWindow:(r:Range)=>void; onSelect:(id:string)=>void; onEdit:(id:string,patch:Interval)=>void; onPickTime:(t:number)=>void;
};
const palette = ['#176595','#b33d23','#397246','#764ba0','#936214','#086e77','#993672'];
const escape = (s:string) => s.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const engineConfig = {responsive:true, scrollZoom:true, displayModeBar:false, displaylogo:false, doubleClick:'autosize' as const, edits:{shapePosition:true}};

function makeFigure(p:Props, curves:Curve[]) {
  const resources = [...new Set(p.actions.flatMap(a=>a.resources.length ? a.resources : ['Без ресурса']))];
  const rows = p.density.length ? ['Обзор',...resources] : resources;
  const data:Data[] = [], shapes:EditableShape[] = [], annotations:Partial<Annotations>[] = [];
  const editable = new Map<number,{id:string; interval:Interval; row:number}>();
  const xSuffix = (i:number) => i===0 ? '' : String(i+1);
  const clock = new Intl.DateTimeFormat('ru-RU',{hour:'2-digit', minute:'2-digit', ...(p.range[1]-p.range[0] < 180 ? {second:'2-digit'} : {}),
    ...(p.zone==='UTC' ? {timeZone:'UTC'} : {}), ...(p.range[1]-p.range[0]>86400 ? {day:'2-digit',month:'2-digit'} : {})});
  const origin=Date.parse(/(?:Z|[+-]\d\d:\d\d)$/.test(p.epoch) ? p.epoch : p.epoch+'Z');
  const timeLabel=(t:number)=>Number.isFinite(origin) ? clock.format(new Date(origin+t*1000)) : String(t);
  const laneHeight=Math.max(86,Math.min(350,rows.length*33));
  const heights=[laneHeight,...curves.map(()=>121)], gap=42;
  const innerHeight=heights.reduce((sum,n)=>sum+n,0)+gap*curves.length;
  const groupNames = new Set(curves.flatMap(curve=>curve.groups.map(group=>group.label)));
  const legend = groupNames.size > 1;
  const layout:Partial<Layout> = {
    autosize:true, height:innerHeight+(legend?110:76), margin:{l:86,r:24,b:legend?68:36,t:40,pad:0},
    barmode:'overlay', bargap:.18, dragmode:'pan', hovermode:'closest', hoverdistance:14,
    font:{family:'Inter, sans-serif',size:12,color:'#273f4d'}, paper_bgcolor:'#fff', plot_bgcolor:'#f9fbfc',
    showlegend:legend, legend:{orientation:'h',x:0,y:0,yanchor:'bottom',yref:'container',font:{size:11}}, shapes, annotations, uirevision:p.address+':'+p.step+':'+p.variant,
  };
  const axes=layout as Partial<Layout> & Record<string,unknown>;
  let top=innerHeight;
  for(let i=0;i<heights.length;i++){
    const suffix=xSuffix(i), domain:[number,number]=[(top-heights[i])/innerHeight,top/innerHeight];
    top-=heights[i]+gap;
    const x:Partial<LayoutAxis> = {
      type:'linear', range:[...p.range], autorange:false, matches:i ? 'x' : undefined,
      anchor:('y'+suffix) as 'y', side:i ? 'bottom' : 'top', tickmode:'auto', nticks:6,
      showticklabels: i===0 || i===heights.length-1, automargin:true, zeroline:false, gridcolor:'#dce5e9',
      ticks:'outside', ticklen:3, tickcolor:'#8da3af',
    };
    if(p.ticks && p.ticks.values.length){
      const clockLabels=p.clockTicks.map(timeLabel);
      const useClock=!i && p.clockTicks.length>1 && new Set(clockLabels).size===clockLabels.length;
      x.tickmode='array'; x.tickvals=useClock ? p.clockTicks : p.ticks.values;
      x.ticktext=useClock ? clockLabels : p.ticks.labels;
    }
    axes['xaxis'+suffix]={...x, minallowed:0,maxallowed:p.horizon,autorangeoptions:{minallowed:0,maxallowed:p.horizon}, ticklabeloverflow:'hide past div'};
    if(i===0) {
      axes.yaxis={domain,anchor:'x',type:'linear',fixedrange:true,
        range:[Math.max(.5,rows.length-.5),-.5],tickmode:'array',tickvals:rows.map((_,n)=>n),
        ticktext:rows.map(name=>escape(readableName(name,'Ресурс'))),automargin:true,zeroline:false,showgrid:false};
      annotations.push({xref:'paper',yref:'paper',x:0,y:1,xanchor:'left',yanchor:'bottom',yshift:21,
        text:'Расписание · '+p.zone,showarrow:false,font:{size:13,color:'#233f53'}});
    }else{
      const curve=curves[i-1], axis=curve.axis;
      axes['yaxis'+suffix]={domain,anchor:'x'+suffix,fixedrange:true,type:'linear',automargin:true,
        ...(axis ? {autorange:false,range:axis.range,tickmode:'array',tickvals:axis.values,ticktext:axis.labels} : {autorange:true,nticks:4}),
        ticks:'outside',ticklen:3,gridcolor:'#dce5e9',zeroline:false,ticklabeloverflow:'hide past div'};
      const heading=[curve.field.source,readableName(curve.field.label),curve.field.unit,axis?.note].filter(Boolean).join(' · ');
      annotations.push({xref:'paper',yref:'paper',x:0,y:domain[1],xanchor:'left',yanchor:'bottom',
        yshift:4,text:escape(heading),showarrow:false,font:{size:13,color:'#233f53'}});
    }
  }
  if(curves.length){
    annotations.push({xref:'paper',yref:'paper',x:1,y:0,xanchor:'right',yanchor:'top',yshift:-23,
      text:escape(['Время от эпохи, с',p.ticks?.note].filter(Boolean).join(' · ')),showarrow:false});
  }
  const bars:{id:string; y:number; start:number; duration:number; title:string; draft:boolean}[]=[];
  const windows:{y:number; start:number; duration:number}[]=[];
  for(const action of p.actions){
    const interval=p.edits[action.id] ?? action;
    for(const resource of action.resources.length ? action.resources : ['Без ресурса']){
      const y=resources.indexOf(resource)+(p.density.length ? 1 : 0);
      const title=escape([readableName(action.id,'Действие'),readableName(action.target ?? action.goal),resource,
        timeLabel(interval.start_s),String(interval.duration_s)+' с'].join(' · '));
      bars.push({id:action.id,y,start:interval.start_s,duration:interval.duration_s,title,draft:!!p.edits[action.id]});
      for(const [a,b] of action.windows) windows.push({y,start:a,duration:b-a});
      if(p.editable && !action.locked && p.selected===action.id){
        editable.set(shapes.length,{id:action.id,interval,row:y});
        shapes.push({type:'rect',xref:'x',yref:'y',x0:interval.start_s,x1:interval.start_s+interval.duration_s,
          y0:y-.28,y1:y+.28,editable:true,layer:'above',fillcolor:'rgba(26,106,142,0.14)',
          line:{width:2,color:'#175e7d'},name:title});
      }
    }
  }
  data.push({type:'bar',name:'Окно',showlegend:false,orientation:'h',y:windows.map(r=>r.y),x:windows.map(r=>r.duration),
    ...{base:windows.map(r=>r.start)},width:.91,marker:{color:'#dcecdf'},hoverinfo:'skip'});
  data.push({type:'bar',name:'Действия',showlegend:false,orientation:'h',y:bars.map(r=>r.y),x:bars.map(r=>r.duration),
    ...{base:bars.map(r=>r.start)},width:.55,customdata:bars.map(r=>r.id),hovertext:bars.map(r=>r.title),
    hovertemplate:'%{hovertext}<extra></extra>',marker:{color:bars.map(r=>r.draft?'#eabc63':'#74b6cb'),line:{width:1,color:'#27647c'}}});
  if(p.density.length){
    const max=Math.max(...p.density.map(r=>r.actions));
    data.push({type:'bar',orientation:'h',name:'Обзор',showlegend:false,width:.68,y:p.density.map(()=>0),x:p.density.map(r=>r.end_s-r.start_s),
      ...{base:p.density.map(r=>r.start_s)},text:p.density.map(r=>String(r.actions)),textposition:'none',
      marker:{color:p.density.map(r=>'rgba(16,98,127,'+(.16+.82*r.actions/max)+')')},
      hovertemplate:'Действий в интервале: %{text}<extra></extra>'});
  }
  const colors=new Map<string,string>();
  const seen=new Set<string>();
  curves.forEach((curve,i)=>{
    const suffix=String(i+2);
    // Retain the subplot even when a recorded interval contains no samples.
    const groups=curve.groups.length ? curve.groups : [{label:'Нет отсчётов',points:[]}];
    for(const group of groups){
      const color=colors.get(group.label) ?? palette[colors.size%palette.length];colors.set(group.label,color);
      const name=escape(readableName(group.label,'Ряд'));
      data.push({type:'scatter',mode:'lines+markers',name,legendgroup:name,showlegend:legend && !seen.has(name),
        xaxis:('x'+suffix) as 'x',yaxis:('y'+suffix) as 'y',
        x:group.points.map(point=>point[0]),y:group.points.map(point=>point[1]),
        line:{color,width:2.5,shape:'linear',simplify:false},marker:{color,size:5},connectgaps:false,
        text:group.points.map(([t,v])=>v===null ? '' : name+'<br>'+String(t).replace('.',',')+' с · '+String(v).replace('.',',')+' '+escape(curve.field.unit ?? '')),
        hovertemplate:'%{text}<extra></extra>'});
      seen.add(name);
    }
  });
  if(p.cursor!==null){
    // Only scan rectangles are editable shapes. A time marker is a regular trace.
    for(let i=0;i<heights.length;i++){
      const suffix=xSuffix(i), bounds=i===0 ? [-.5,rows.length-.5] : curves[i-1].axis?.range;
      if(!bounds) continue;
      data.push({type:'scatter',mode:'lines',name:'Выбранное время',showlegend:false,hoverinfo:'skip',
        x:[p.cursor,p.cursor],y:bounds,xaxis:('x'+suffix) as 'x',yaxis:('y'+suffix) as 'y',
        line:{width:1,color:'#ab641b',dash:'dot'}});
    }
  }
  return {data,layout,editable};
}

type Engine = Awaited<ReturnType<typeof plotEngine>>;
type Graph = HTMLDivElement & PlotlyHTMLElement & {
  _fullLayout?:Record<string, {range?:number[];_offset?:number;_length?:number}>;
};
function Figure({props,curves}:{props:Props;curves:Curve[]}){
  const host=useRef<Graph|null>(null),api=useRef<Engine|null>(null);
  const [error,setError]=useState('');
  const scene=useMemo(()=>makeFigure(props,curves),[props.actions,props.edits,props.density,props.selected,props.editable,
    props.range[0],props.range[1],props.ticks,props.clockTicks,props.epoch,props.zone,props.cursor,props.horizon,curves]);
  const latest=useRef({props,scene});latest.current={props,scene};
  const applied=useRef<typeof scene|null>(null), rendering=useRef(false);
  useEffect(()=>{
    const el=host.current!;
    let alive=true, ready=false;
    let drawn=latest.current.scene;
    function inspectAxes(){
      if(!el._fullLayout)return;
      const axes=Object.entries(el._fullLayout).filter(([key,a])=>/^xaxis\d*$/.test(key)&&a.range);
      el.dataset.timeRanges=JSON.stringify(axes.map(([,a])=>a.range));
        for(const path of el.querySelectorAll<SVGElement>('.shapelayer path[data-index]')){
          const record=drawn.editable.get(Number(path.dataset.index));
          if(!record)continue;
          path.dataset.actionId=record.id;
          let title=path.querySelector<SVGTitleElement>('title');
          if(!title){title=document.createElementNS('http://www.w3.org/2000/svg','title');path.append(title);}
          title.textContent=readableName(record.id,'Действие')+' · '+record.interval.start_s+' с · '+record.interval.duration_s+' с';
        }
    }
    function relayout(update:PlotRelayoutEvent){
      const event=update as Record<string,unknown>;
      const {props:p,scene:s}=latest.current;
      for(const [index,record] of s.editable){
        const prefix='shapes['+index+'].';
        if(!Object.keys(event).some(k=>k.startsWith(prefix)))continue;
        const left=Number(event[prefix+'x0'] ?? record.interval.start_s);
        const right=Number(event[prefix+'x1'] ?? record.interval.start_s+record.interval.duration_s);
        if(Math.abs(left-record.interval.start_s)+Math.abs(right-left-record.interval.duration_s)<1e-10){
          const y0=Number(event[prefix+'y0'] ?? record.row-.28),y1=Number(event[prefix+'y1'] ?? record.row+.28);
          if(Math.abs(y0-record.row+.28)+Math.abs(y1-record.row-.28)>1e-8)
            void api.current?.relayout(el,{[prefix+'y0']:record.row-.28,[prefix+'y1']:record.row+.28});
          return;
        }
        if(Number.isFinite(left)&&Number.isFinite(right)&&right>left){
          p.onEdit(record.id,{start_s:left,duration_s:right-left});
        }
        return;
      }
      for(const key of Object.keys(event)){
        const match=/^(xaxis\d*)\.(?:autorange|range(?:\[0\])?)$/.exec(key);
        if(!match)continue;
        const r=el._fullLayout?.[match[1]]?.range;
        if(r && r.length===2 && r.every(Number.isFinite) && (Math.abs(r[0]-p.range[0])+Math.abs(r[1]-p.range[1])>1e-9))
          p.onWindow([r[0],r[1]]);
        break;
      }
      inspectAxes();
    }
    let scheduled=false;
    async function draw(){
      if(!alive || !api.current || rendering.current || applied.current===latest.current.scene)return;
      rendering.current=true;
      const current=latest.current.scene;
      drawn=current;
      try{
        await api.current.react(el,current.data,current.layout,engineConfig);
        if(!alive)return;
        if(!ready){
          el.on('plotly_relayout',relayout);
          el.on('plotly_click',event=>{
            const point=event.points?.[0];
            if(!point)return;
            if(point.data.name==='Действия' && typeof point.customdata==='string')latest.current.props.onSelect(point.customdata);
            else if(point.data.type==='scatter' && typeof point.x==='number')latest.current.props.onPickTime(point.x);
          });
          el.on('plotly_afterplot',inspectAxes);
          ready=true;
        }
        applied.current=current;
        inspectAxes();

      }catch(reason){if(alive)setError(String(reason));applied.current=current;}
      finally{
        rendering.current=false;
        if(alive && applied.current!==latest.current.scene && !scheduled){scheduled=true;queueMicrotask(()=>{scheduled=false;void draw();});}
      }
    }
    redraw.current=draw;
    void plotEngine().then(engine=>{if(alive){api.current=engine;void draw();}}).catch(reason=>{if(alive)setError(String(reason));});
    const observer=new ResizeObserver(()=>{
      if(ready && api.current && el.clientWidth>0)void api.current.Plots.resize(el);
    });
    observer.observe(el);
    return ()=>{alive=false;observer.disconnect();redraw.current=null;if(api.current)api.current.purge(el);api.current=null;applied.current=null;};
  },[]);
  const redraw = useRef<(()=>void)|null>(null);
  useEffect(()=>{redraw.current?.();},[scene]);
  return <><div className="aps-calendar-figure" ref={host} tabIndex={0} role="region" aria-label="Расписание и связанные графики"
    onKeyDown={event=>{
      const [a,b]=props.range,w=b-a,m=(a+b)/2;
      if(event.key==='Home')props.onWindow([0,props.horizon]);
      else if(event.key==='+'||event.key==='=')props.onWindow([m-w/4,m+w/4]);
      else if(event.key==='-')props.onWindow([m-w,m+w]);
      else if(event.key==='ArrowRight')props.onWindow([a+w/4,b+w/4]);
      else if(event.key==='ArrowLeft')props.onWindow([a-w/4,b-w/4]);
      else return;
      event.preventDefault();
    }}/>{error && <p role="alert">{error}</p>}</>;
}

const pageSize=8;
export default function CalendarFigure(props:Props){
  const params=new URLSearchParams();
  if(props.step!==null)params.set('step',props.step);
  if(props.variant!==undefined)params.set('variant',props.variant);
  const url=props.address+'/series?'+params,storage='aps-plots:'+url;
  const [selected,setSelected]=useState<string[]>(()=>{
    try{const list=JSON.parse(sessionStorage.getItem(storage) ?? '[]');return Array.isArray(list)?list.filter(x=>typeof x==='string'):[];}
    catch{return [];}
  });
  const [pages,setPages]=useState<Record<string,number>>({});
  const fields=useQuery({queryKey:['calendar-fields',url],enabled:props.showCharts,
    queryFn:()=>request<{fields:Field[]}>(url),staleTime:Infinity});
  const visibleFields=useMemo(()=>props.showCharts ? selected.flatMap(id=>fields.data?.fields.filter(f=>f.id===id) ?? []) : [],
    [props.showCharts,selected,fields.data]);
  const requests=useMemo(()=>visibleFields.flatMap(field=>Array.from({length:pages[field.id] ?? 1},(_,i)=>({field,offset:i*pageSize}))),
    [visibleFields,pages]);
  const [a,b]=props.range;
  const results=useQueries({queries:requests.map(({field,offset})=>({
    queryKey:['calendar-plot-series',url,field.id,a,b,offset],staleTime:Infinity,
    queryFn:()=>request<SeriesPage>(url+'&'+new URLSearchParams({field:field.id,start_s:String(a),end_s:String(b),group_offset:String(offset)})),
  })),combine:rows=>rows.map(row=>({data:row.data,error:row.error?.message}))});
  const curves=useMemo(()=>visibleFields.map(field=>{
    const matching=results.filter((_,i)=>requests[i].field.id===field.id);
    return {field,axis:matching.find(row=>row.data?.axis)?.data?.axis ?? null,groups:matching.flatMap(row=>row.data?.groups ?? [])};
  }),[visibleFields,requests,results]);
  function choose(ids:string[]){
    setSelected(ids);
    try{sessionStorage.setItem(storage,JSON.stringify(ids));}catch{/* the active figure remains available */}
  }
  return <section aria-label="Интерактивный календарь">
    {props.showCharts && <div className="plot-choices"><label>Добавить график<select aria-label="Добавить график" value="" onChange={e=>choose([...selected,e.currentTarget.value])}>
      <option value="">Выберите величину</option>{fields.data?.fields.filter(f=>!selected.includes(f.id)).map(f=>
        <option key={f.id} value={f.id}>{f.source} · {readableName(f.label)} {f.unit ? '('+f.unit+')' : ''}</option>)}</select></label>
      {visibleFields.map(field=><button key={field.id} onClick={()=>choose(selected.filter(id=>id!==field.id))}
        aria-label={'Убрать график '+field.label}>{readableName(field.label)} ×</button>)}
      {fields.isPending && <small role="status">Чтение рядов…</small>}{fields.error && <p role="alert">{String(fields.error)}</p>}</div>}
    <Figure props={props} curves={curves}/>
    {requests.map(({field,offset},i)=>results[i].error ? <p key={field.id+offset} role="alert">{results[i].error}</p>
      : results[i].data?.next_offset!=null && offset===(pages[field.id]??1)*pageSize-pageSize ?
        <button key={field.id} onClick={()=>setPages({...pages,[field.id]:(pages[field.id]??1)+1})}>Ещё каналы · {field.label}</button> : null)}
    {visibleFields.map((field,i)=>results.some((row,j)=>requests[j].field.id===field.id && row.data) && !curves[i].groups.length
      ? <small key={field.id}>Нет отсчётов · {field.label}</small> : null)}
  </section>;
}
