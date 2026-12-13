import {dragInterval,calendarLanes, activityStyle, basisLabels, type Activity, type DriveInterval} from './calendar-lanes.ts';
import {calendarClock} from './calendar-clock.ts';
import {slotTime, type Member} from './calendar-draft.ts';
import {SpatialPanels} from './calendar-spatial.tsx';
import type {ReactNode} from 'react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useQueries, useQuery } from '@tanstack/react-query';
import type { Annotations, Data, Layout, LayoutAxis, PlotlyHTMLElement, PlotRelayoutEvent, Shape } from 'plotly.js';
import { request } from '../api.ts';
import {ChartPicker, LanePicker, cleanField, plotSource, baselinePanel, rulePanel, tablePanel, networkPanel, mapPanel, orbitPanel, type ScanScope, type PlotField as Field} from './calendar-picker.tsx';
import BaselineInspector from './calendar-baselines.tsx';
import {SolverInspector} from './calendar-solver.tsx';
import { plotEngine } from './plot-engine.ts';
import { readableName } from '../presentation.ts';

export type Interval = {start_s:number; duration_s:number};
export type CalendarAction = Interval & {start_utc:string; id:string; goal:string; target:string|null; kind:string; resources:string[]; activities?:Activity[]; target_label?:string; locked:boolean; windows:number[][]; block_id?:string|null; members?:Member[]};
export type DensityBin = {start_s:number; end_s:number; actions:number};
export type AxisTicks = {range:[number,number]; values:number[]; labels:string[]; note:string; offset:number; power:number};
type Range = [number,number];
type Group = {label:string; resource_id?:string; points:[number,number|null][]};
type Series = {groups:Group[]; axis:AxisTicks|null; partial?:boolean};
type SeriesPage = Series & {next_offset:number|null};
type Curve = {field:Field; groups:Group[]; axis:AxisTicks|null};
type EditableShape = Partial<Shape> & {editable:boolean};
export type PickedActivity = Interval & {parent:string; actor:string; mode:string; basis:string; target:string; derived:boolean};
type Props = {
  address:string; step:string|null; variant?:string; preferences:string; selectedGoal:string; station:string; onStation:(id:string)=>void; onScan:(id:string,t:number)=>void; networkAvailable:boolean; zone:string;
  resourceLabels:Record<string,string>; driveIntervals:DriveInterval[]; actions:CalendarAction[]; density:DensityBin[]; edits:Record<string,Interval>; selected:string;
  quantum:number; range:Range; ticks:AxisTicks; clockTicks:number[]; clockUtc:string[]; horizon:number; cursor:number|null; editable:boolean;
  onWindow:(r:Range)=>void; onActivity:(activity:PickedActivity)=>void; onEdit:(id:string,patch:Interval)=>void; onPickTime:(t:number)=>void;
  onInsert?:(time:number)=>void;
};
const palette = ['#176595','#b33d23','#397246','#764ba0','#936214','#086e77','#993672'];
const escape = (s:string) => s.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const engineConfig = {responsive:true, scrollZoom:true, displayModeBar:false, displaylogo:false, showTips:false, doubleClick:'autosize' as const, edits:{shapePosition:true}};

function wrapAxisHeading(text:string, width:number, context:CanvasRenderingContext2D) {
  const lines:string[]=[];
  let line='';
  for(const word of text.split(/\s+/)){
    if(line && context.measureText(line+' '+word).width > width){
      lines.push(line); line='';
    }
    if(context.measureText(word).width <= width){
      line=line ? line+' '+word : word;
    }else{
      for(const char of word){
        if(line && context.measureText(line+char).width > width){ lines.push(line); line=''; }
        line+=char;
      }
    }
  }
  if(line)lines.push(line);
  return lines;
}

function makeFigure(p:Props, curves:Curve[], figureWidth:number, toolbarHeight:number, hidden:Set<string>) {
  const traceResources=new Map<number,string>();
  const scheduled = p.actions.map(action=>{
    const parts = action.activities ?? (action.resources.length ? action.resources : ['Без ресурса'])
      .map(actor=>({actor,mode:action.kind,role:'resource',basis:'plan'}));
    return {action, interval:p.edits[action.id] ?? action,
      parts:parts.map((part,i)=>({...part, key:'action:'+i+':'+action.id}))};
  });
  // A recorded axis movement has its own time span. Dragging a scan cannot move an old drive trace.
  const originalTimes = new Map(p.actions.map(action => [action.id, action]));
  const drives=p.driveIntervals.filter(move => {
    const edit = p.edits[move.action_id];
    if (!edit) return true;
    const original = originalTimes.get(move.action_id);
    return original?.start_s === edit.start_s && original.duration_s === edit.duration_s;
  }).map((move,i)=>({
    ...move,target:readableName(move.target,'Цель'),id:'drive:'+i,resources:[move.actor],motion:true,
  }));
  // Synthetic layout keys are private to the figure. Action IDs in clicks stay those from MSB.
  const layoutRows = [...scheduled.flatMap(({parts,interval})=>
    parts.map(part=>({id:part.key, resources:[part.actor], mode:part.mode, role:part.role, start_s:interval.start_s,duration_s:interval.duration_s}))), ...drives];
  const {rows,assigned,motionRows,contactLabels,choices}=calendarLanes(layoutRows,{},!!p.density.length,hidden,p.resourceLabels);
  const resourceLabel=(id:string)=>readableName(p.resourceLabels[id] ?? id,'Ресурс');
  const data:Data[] = [], shapes:EditableShape[] = [], annotations:Partial<Annotations>[] = [];
  const editable = new Map<number,{id:string; interval:Interval; row:number; activity:PickedActivity}>();
  const xSuffix = (i:number) => i===0 ? '' : String(i+1);
  const span=p.range[1]-p.range[0];
  const timeLabel=calendarClock(span, p.zone==='UTC' ? 'UTC' : undefined);
  const clockLabels=p.clockUtc.map(timeLabel);
  const hasClock=clockLabels.length>1 && new Set(clockLabels).size===clockLabels.length;
  const resourceRows = assigned.size + (p.density.length ? 1 : 0);
  const laneHeight = Math.max(86,32*resourceRows,Math.min(460,resourceRows*46)) + (rows.length-resourceRows)*32;
  const legend = curves.some(curve=>curve.groups.length>1);
  const legendBeside = legend && figureWidth >= 700;
  const leftMargin=figureWidth<550 ? 72 : 160, rightMargin=legendBeside ? 170 : 24;
  const ctx=document.createElement('canvas').getContext('2d')!;
  ctx.font='13px Inter, sans-serif';
  const selectedFields=curves.map(curve=>curve.field);
  const headings=curves.map(({field,axis})=>wrapAxisHeading(
    [[cleanField(field.label),plotSource(field,selectedFields)].filter(Boolean).join(', '),field.unit && field.unit!=='1'?'('+field.unit+')':'',axis?.note].filter(Boolean).join(' '),
    Math.max(45,figureWidth-leftMargin-rightMargin-12), ctx));
  const heights=[laneHeight,...curves.map(()=>121)];
  const gaps=headings.map((lines,i)=>42+Math.max(0,lines.length-1)*18+(i===0?toolbarHeight:0));
  const innerHeight=heights.reduce((sum,n)=>sum+n,0)+gaps.reduce((sum,n)=>sum+n,0);
  const bottomMargin=legend && !legendBeside ? 152 : 36;
  const channelLegend={orientation:'v',x:legendBeside?1.02:0,y:legendBeside?1:0,xanchor:'left',
    yanchor:legendBeside?'top':'bottom',yref:legendBeside?'paper':'container',maxheight:legendBeside?1:110,font:{size:11}} as const;
  const layout:Partial<Layout> = {
    width:figureWidth, height:innerHeight+bottomMargin+40, margin:{l:leftMargin,r:rightMargin,b:bottomMargin,t:40,pad:0},
    barmode:'overlay', bargap:.18, dragmode:'pan', hovermode:'closest', hoverdistance:14,
    font:{family:'Inter, sans-serif',size:12,color:'#273f4d'}, paper_bgcolor:'#fff', plot_bgcolor:'#f9fbfc',
    showlegend:legend, legend:channelLegend,
    shapes, annotations, uirevision:p.address+':'+p.step+':'+p.variant,
  };
  const axes=layout as Partial<Layout> & Record<string,unknown>;
  let top=innerHeight;
  for(let i=0;i<heights.length;i++){
    const suffix=xSuffix(i), domain:[number,number]=[(top-heights[i])/innerHeight,top/innerHeight];
    top-=heights[i]+(gaps[i] ?? 0);
    const x:Partial<LayoutAxis> = {
      type:'linear', range:[...p.range], autorange:false, matches:i ? 'x' : undefined,
      anchor:('y'+suffix) as 'y', side:i ? 'bottom' : 'top', tickmode:'auto', nticks:6,
      showticklabels: i===0 || i===heights.length-1, automargin:true, zeroline:false, gridcolor:'#dce5e9',
      ticks:'outside', ticklen:3, tickcolor:'#8da3af',
    };
    if(p.ticks && p.ticks.values.length){
      const useClock=!i && hasClock;
      const labels=useClock ? clockLabels : p.ticks.labels, values=useClock ? p.clockTicks : p.ticks.values;
      let lastRight=-Infinity;
      x.tickmode='array'; x.tickvals=values;
      x.ticktext=labels.map((label,n)=>{
        const center=(values[n]-p.range[0])/span*(figureWidth-leftMargin-rightMargin);
        const half=ctx.measureText(label).width/2;
        if(center-half<lastRight+6)return '';
        lastRight=center+half;return label;
      });
    }
    axes['xaxis'+suffix]={...x, minallowed:0,maxallowed:p.horizon,autorangeoptions:{minallowed:0,maxallowed:p.horizon}, ticklabeloverflow:'hide past div'};
    if(i===0) {
      axes.yaxis={domain,anchor:'x',type:'linear',fixedrange:true,
        range:[Math.max(.5,rows.length-.5),-.5],tickmode:'array',tickvals:rows.map((_,n)=>n),
        ticktext:rows.map((name,i)=>motionRows.has(i) ? 'Привод' :
          [escape(resourceLabel(name)),contactLabels.get(i)].filter(Boolean).join('<br>')),automargin:true,zeroline:false,showgrid:false};
      annotations.push({xref:'paper',yref:'paper',x:0,y:1,xanchor:'left',yanchor:'bottom',yshift:21,
        text:(hasClock ? p.zone : ['Секунды от эпохи',p.ticks?.note].filter(Boolean).join(' ')),showarrow:false,font:{size:13,color:'#233f53'}});
    }else{
      const curve=curves[i-1], axis=curve.axis;
      axes['yaxis'+suffix]={domain,anchor:'x'+suffix,fixedrange:true,type:'linear',automargin:true,
        ...(axis ? {autorange:false,range:axis.range,tickmode:'array',tickvals:axis.values,ticktext:axis.labels.map(escape)} : {autorange:true,nticks:4}),
        ticks:'outside',ticklen:3,gridcolor:'#dce5e9',zeroline:false,ticklabeloverflow:'hide past div'};
      annotations.push({xref:'paper',yref:'paper',x:0,y:domain[1],xanchor:'left',yanchor:'bottom',
        yshift:4,text:headings[i-1].map(escape).join('<br>'),align:'left',showarrow:false,font:{size:13,color:'#233f53'}});
    }
  }
  if(curves.length){
    annotations.push({xref:'paper',yref:'paper',x:1,y:0,xanchor:'right',yanchor:'top',yshift:-23,
      text:escape(['Время от эпохи, с',p.ticks?.note].filter(Boolean).join(', ')),showarrow:false});
  }
  const bars:{id:string;kind:string; y:number; start:number; duration:number; title:string; draft:boolean}[]=[];
  const activityInfo:PickedActivity[]=[];
  for(const {action,interval,parts} of scheduled){
    const target=readableName(action.target_label ?? action.target ?? action.goal,'Цель');
    for(const part of parts){
      const resource=part.actor,y=assigned.get(resource)?.get(part.key);
      if (y===undefined) continue;
      const title=escape([resourceLabel(resource),activityStyle(part.mode).label,target,
        basisLabels[p.edits[action.id]?'draft':part.basis] ?? part.basis,
        action.start_utc && interval.start_s===action.start_s ? timeLabel(action.start_utc) : interval.start_s+' с от эпохи',String(interval.duration_s)+' с'].join(', '));
      const activity={start_s:interval.start_s,duration_s:interval.duration_s,parent:action.id,actor:resource,mode:part.mode,basis:p.edits[action.id]?'draft':part.basis,
        target,derived:false};
      activityInfo.push(activity);
      bars.push({id:action.id,kind:part.mode,y,start:interval.start_s,duration:interval.duration_s,title,draft:!!p.edits[action.id]});
      if(p.editable && !action.locked && !action.block_id && p.selected===action.id){
        editable.set(shapes.length,{id:action.id,interval,row:y,activity});
        shapes.push({type:'rect',xref:'x',yref:'y',x0:interval.start_s,x1:interval.start_s+interval.duration_s,
          y0:y-.21,y1:y+.21,editable:true,layer:'above',fillcolor:'rgba(26,106,142,0.14)',
          line:{width:2,color:'#175e7d'},name:title});
      }
    }
  }
  for(const move of drives){
    const y=assigned.get(move.actor)?.get(move.id);
    if (y===undefined) continue;
    activityInfo.push({parent:move.action_id,actor:move.actor,mode:move.mode,basis:move.basis,target:move.target,
      start_s:move.start_s,duration_s:move.duration_s,derived:true});
    const title=escape([resourceLabel(move.actor),activityStyle(move.mode).label,move.target,
      basisLabels[move.basis],move.start_s.toFixed(2)+' с от эпохи',move.duration_s.toFixed(2)+' с'].join(', '));
    bars.push({id:move.action_id,kind:move.mode,y,start:move.start_s,duration:move.duration_s,title,draft:false});
  }
  // Label only the visible part of a slot, without changing its clock or its click target.
  const pixelsPerSecond=(figureWidth-leftMargin-rightMargin)/span;
  const laneBars=new Map<number,typeof bars>();
  for(const bar of bars){const list=laneBars.get(bar.y) ?? [];list.push(bar);laneBars.set(bar.y,list);}
  for(const list of laneBars.values()){
    list.sort((a,b)=>a.start-b.start);
    let occupiedUntil=p.range[0];
    for(let i=0;i<list.length;i++){
      const bar=list[i],end=bar.start+bar.duration,style=activityStyle(bar.kind);
      const needed=4+ctx.measureText(style.short).width;
      const next=Math.min(list[i+1]?.start ?? p.range[1],p.range[1]);
      const left=Math.max(bar.start,p.range[0]),right=Math.min(end,p.range[1]);
      if(right<=left)continue;
      if((right-left)*pixelsPerSecond>needed){
        if(left!==bar.start || right!==end)
          annotations.push({xref:'x',yref:'y',x:(left+right)/2,y:bar.y,text:escape(style.short),
            font:{size:11,color:'#fff'},showarrow:false,captureevents:false});
      }else{
        const room=(needed+5)/pixelsPerSecond;
        const after=next-end>=room;
        if(after || bar.start-occupiedUntil>=room){
          annotations.push({xref:'x',yref:'y',x:after?end:bar.start,y:bar.y,xanchor:after?'left':'right',xshift:after?2:-2,
            text:escape(style.short),font:{size:11,color:style.color},showarrow:false,captureevents:false});
          if(after)occupiedUntil=end+room;
        }
      }
      occupiedUntil=Math.max(occupiedUntil,end);
    }
  }
  const activityTrace:Data & {meta:PickedActivity[]} = {type:'bar',name:'Действия',meta:activityInfo,showlegend:false,orientation:'h',y:bars.map(r=>r.y),x:bars.map(r=>r.duration),
    ...{base:bars.map(r=>r.start)},width:.42,customdata:bars.map(r=>r.id),hovertext:bars.map(r=>r.title),
    text:bars.map(r=>r.start>=p.range[0] && r.start+r.duration<=p.range[1] &&
      r.duration*pixelsPerSecond>4+ctx.measureText(activityStyle(r.kind).short).width ? activityStyle(r.kind).short : ''),
    textposition:'inside',insidetextanchor:'middle',textfont:{color:'#fff',size:11},
    hovertemplate:'%{hovertext}<extra></extra>',marker:{color:bars.map(r=>activityStyle(r.kind).color),
      line:{width:bars.map(r=>r.draft || p.station===rows[r.y]?2:1),color:bars.map(r=>r.draft?'#b66b0f':'#334e60')}}};
  data.push(activityTrace);
  if (!bars.length && choices.length && !p.density.length)
    annotations.push({xref:'paper',x:.5,yref:'y',y:0,text:'Все дорожки скрыты',showarrow:false});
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
      const name=escape(cleanField(group.label));
      if(group.resource_id)traceResources.set(data.length,group.resource_id);
      data.push({type:'scatter',mode:'lines+markers',name,legendgroup:name,showlegend:legend && !seen.has(name),
        xaxis:('x'+suffix) as 'x',yaxis:('y'+suffix) as 'y',
        x:group.points.map(point=>point[0]),y:group.points.map(point=>point[1]),
        line:{color,width:p.station && p.station===group.resource_id?4:2.5,shape:curve.field.line_shape ?? 'linear',simplify:false},marker:{color,size:5},connectgaps:false,
        text:group.points.map(([t,v])=>{
          if(v===null)return '';
          const discrete=curve.field.kind==='category'||curve.field.kind==='switch';
          const value=discrete && curve.axis ? curve.axis.labels[curve.axis.values.indexOf(v)] : String(v).replace('.',',');
          return name+'<br>'+String(t).replace('.',',')+' с, '+escape(value ?? String(v))+' '+escape(curve.field.unit ?? '');
        }),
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
  return {data,layout,editable,traceResources,bars,choices};
}

type Engine = Awaited<ReturnType<typeof plotEngine>>;
type Graph = HTMLDivElement & PlotlyHTMLElement & {
  _fullLayout?:Record<string, {range?:number[];_offset?:number;_length?:number}>;
};
function Figure({props,curves,toolbar,children}:{props:Props;curves:Curve[];toolbar:ReactNode;children:ReactNode}){
  const host=useRef<Graph|null>(null),api=useRef<Engine|null>(null);
  const [error,setError]=useState('');
  const [width,setWidth]=useState(1050);
  const toolsRef=useRef<HTMLDivElement>(null);
  const [toolsHeight,setToolsHeight]=useState(44);
  const [pickingLanes,setPickingLanes]=useState(false);
  const storage='aps-lanes:'+props.preferences;
  const [hidden,setHidden]=useState<Set<string>>(()=>{
    try { return new Set(JSON.parse(sessionStorage.getItem(storage) ?? '[]')); }
    catch { return new Set(); }
  });
  const scene=useMemo(()=>makeFigure(props,curves,width,toolsHeight,hidden),[width,toolsHeight,hidden,props.address,props.step,props.variant,props.actions,props.driveIntervals,props.resourceLabels,props.edits,props.density,props.selected,props.editable,
    props.range[0],props.range[1],props.ticks,props.clockTicks,props.clockUtc,props.station,props.zone,props.cursor,props.horizon,curves]);
  const latest=useRef({props,scene});latest.current={props,scene};
  const applied=useRef<typeof scene|null>(null), rendering=useRef(false);
  useEffect(()=>{
    const el=host.current!;
    let alive=true, ready=false;
    let drawn=latest.current.scene;
    function selectActivity(activity:PickedActivity){
      latest.current.props.onStation(activity.actor);
      latest.current.props.onActivity(activity);
    }
    // Plotly handles dragging the editable rectangle itself. A tap on that same
    // rectangle should inspect the operation beneath it, just like a tap on a bar.
    let press:{pointer:number;x:number;y:number;activity?:PickedActivity;time?:number}|null=null;
    function shapeDown(event:PointerEvent){
      press=null;
      if(event.button!==0 || !event.isPrimary || event.shiftKey || !(event.target instanceof Element))return;
      const shape=event.target.closest<SVGElement>('.shapelayer path[data-index]');
      const record=shape && drawn.editable.get(Number(shape.dataset.index));
      const start={pointer:event.pointerId,x:event.clientX,y:event.clientY};
      if(record)press={...start,activity:record.activity};
      else if(latest.current.props.onInsert && (drawn.bars.length || !drawn.choices.length) && el._fullLayout && event.target.closest('.nsewdrag')){
        const box=el.getBoundingClientRect(), p=latest.current.props;
        const time=slotTime(el._fullLayout,start.x-box.left,start.y-box.top,p.quantum,drawn.bars,!!p.density.length);
        if(time!==null)press={...start,time};
      }
    }
    function shapeMove(event:PointerEvent){
      if(press?.pointer===event.pointerId && Math.hypot(event.clientX-press.x,event.clientY-press.y)>3)press=null;
    }
    function shapeUp(event:PointerEvent){
      shapeMove(event);
      if(press?.pointer!==event.pointerId)return;
      const {activity,time}=press;
      press=null;
      if(activity)selectActivity(activity);
      else if(time!==undefined)latest.current.props.onInsert?.(time);
    }
    function shapeCancel(){press=null;}
    el.addEventListener('pointerdown',shapeDown,true);
    window.addEventListener('pointermove',shapeMove,true);
    window.addEventListener('pointerup',shapeUp,true);
    window.addEventListener('pointercancel',shapeCancel,true);
    function inspectAxes(){
      if(!el._fullLayout)return;
      const yAxis=el._fullLayout.yaxis;
      if(toolsRef.current && typeof yAxis?._offset==='number' && typeof yAxis._length==='number')
        toolsRef.current.style.setProperty('--after-schedule',(yAxis._offset+yAxis._length+6)+'px');
      const axes=Object.entries(el._fullLayout).filter(([key,a])=>/^xaxis\d*$/.test(key)&&a.range);
      el.dataset.timeRanges=JSON.stringify(axes.map(([,a])=>a.range));
        for(const path of el.querySelectorAll<SVGElement>('.shapelayer path[data-index]')){
          const record=drawn.editable.get(Number(path.dataset.index));
          if(!record)continue;
          path.dataset.actionId=record.id;
          let title=path.querySelector<SVGTitleElement>('title');
          if(!title){title=document.createElementNS('http://www.w3.org/2000/svg','title');path.append(title);}
          title.textContent=[activityStyle(record.activity.mode).label,record.activity.target,record.interval.start_s+' с, '+record.interval.duration_s+' с'].join(', ');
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
          const y0=Number(event[prefix+'y0'] ?? record.row-.21),y1=Number(event[prefix+'y1'] ?? record.row+.21);
          if(Math.abs(y0-record.row+.21)+Math.abs(y1-record.row-.21)>1e-8)
            void api.current?.relayout(el,{[prefix+'y0']:record.row-.21,[prefix+'y1']:record.row+.21});
          return;
        }
        if(Number.isFinite(left)&&Number.isFinite(right)&&right>left){
          p.onEdit(record.id,dragInterval(record.interval,left,right,p.quantum));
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
            if(point.data.name==='Действия' && typeof point.customdata==='string'){
              const trace=point.data as Data & {meta:PickedActivity[]};
              const activity=trace.meta[point.pointNumber];
              if(activity)selectActivity(activity);
            }
            else if(point.data.type==='scatter' && typeof point.x==='number'){
              const resource=drawn.traceResources.get(point.curveNumber);if(resource)latest.current.props.onStation(resource);
              latest.current.props.onPickTime(point.x);
            }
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
    const observer=new ResizeObserver(([entry])=>{
      if(entry.contentRect.width>0)setWidth(Math.floor(entry.contentRect.width));
    });
    observer.observe(el);
    const toolsObserver=new ResizeObserver(([entry])=>setToolsHeight(Math.ceil(entry.contentRect.height)+8));
    if(toolsRef.current)toolsObserver.observe(toolsRef.current);
    return ()=>{
      alive=false;observer.disconnect();toolsObserver.disconnect();redraw.current=null;
      el.removeEventListener('pointerdown',shapeDown,true);
      window.removeEventListener('pointermove',shapeMove,true);
      window.removeEventListener('pointerup',shapeUp,true);
      window.removeEventListener('pointercancel',shapeCancel,true);
      if(api.current)api.current.purge(el);api.current=null;applied.current=null;
    };
  },[]);
  const redraw = useRef<(()=>void)|null>(null);
  useEffect(()=>{redraw.current?.();},[scene]);
  return <div className="calendar-plot-stack"><div className="aps-calendar-figure" ref={host} tabIndex={0} role="region" aria-label="Расписание и связанные графики"
    onKeyDown={event=>{
      const [a,b]=props.range,w=b-a,m=(a+b)/2;
      if(event.key==='Home')props.onWindow([0,props.horizon]);
      else if(event.key==='+'||event.key==='=')props.onWindow([m-w/4,m+w/4]);
      else if(event.key==='-')props.onWindow([m-w,m+w]);
      else if(event.key==='ArrowRight')props.onWindow([a+w/4,b+w/4]);
      else if(event.key==='ArrowLeft')props.onWindow([a-w/4,b-w/4]);
      else return;
      event.preventDefault();
    }}/><div ref={toolsRef} className={'below-schedule'+(curves.length?' between-tracks':'')}>
      <div className="calendar-data-controls">
        <button aria-expanded={pickingLanes} onClick={()=>setPickingLanes(!pickingLanes)}>Дорожки</button>
        {toolbar}
      </div>
      {pickingLanes && <LanePicker choices={scene.choices} hidden={hidden} change={next=>{
        setHidden(next);
        try { sessionStorage.setItem(storage,JSON.stringify([...next])); } catch { /* use the current view */ }
      }}/>}
      {children}
    </div>
    {error && <p role="alert">{error}</p>}</div>;
}

async function loadChannels(url:string,field:Field,start:number,end:number,scope:ScanScope|null,signal:AbortSignal){
  const params=new URLSearchParams({field:field.id,start_s:String(start),end_s:String(end),line_context:'true'});
  if(field.constraint_goals && scope){params.set('constraint_goal',scope.goal);params.set('constraint_action',scope.id);}
  const series:Series={groups:[],axis:null};
  let offset=0;
  for(;;){
    signal.throwIfAborted();
    params.set('group_offset',String(offset));
    const page=await request<SeriesPage>(url+'&'+params);
    series.groups.push(...page.groups);series.axis??=page.axis;series.partial||=page.partial;
    if(page.next_offset==null)return series;
    if(page.next_offset<=offset)throw new Error('Не удалось дочитать каналы выбранной величины.');
    offset=page.next_offset;
  }
}
export default function CalendarFigure(props:Props){
  const params=new URLSearchParams();
  if(props.step!==null)params.set('step',props.step);
  if(props.variant!==undefined)params.set('variant',props.variant);
  const url=props.address+'/series?'+params,storage='aps-plots:'+props.preferences;
  const [{selected,scope},setOrder]=useState<{selected:string[];scope:ScanScope|null}>(()=>{
    try{
      const saved=JSON.parse(sessionStorage.getItem(storage) ?? '[]'),ids=Array.isArray(saved)?saved:saved.selected;
      const scan=saved?.scope;
      return {selected:Array.isArray(ids)?ids.filter(id=>typeof id==='string'):[],
        scope:typeof scan?.id==='string' && typeof scan?.goal==='string'?scan:null};
    }catch{return {selected:[],scope:null};}
  });
  const [choosing,setChoosing]=useState(false),[expanded,setExpanded]=useState(false);
  const [opened,setOpened]=useState<string[]>([]);
  const fields=useQuery({queryKey:['calendar-fields',url],enabled:choosing || selected.includes(baselinePanel) || selected.includes(mapPanel) || selected.includes(orbitPanel) || (expanded && selected.some(id=>!id.startsWith('panel:'))),
    queryFn:()=>request<{fields:Field[];spatial?:string[];baseline_datasets?:string[]}>(url),staleTime:Infinity});
  const visibleFields=useMemo(()=>expanded ? selected.flatMap(id=>fields.data?.fields.filter(f=>f.id===id) ?? []) : [],
    [expanded,selected,fields.data]);
  const previousSeries=useRef(new Map<string,Series>());
  const tag=(field:Field)=>field.constraint_goals && scope ? JSON.stringify(scope) : '';
  const fieldKeys=useMemo(()=>visibleFields.map(field=>JSON.stringify([url,field.id,tag(field)])),[url,visibleFields,scope]);
  const [a,b]=props.range;
  const results=useQueries({queries:visibleFields.map((field,i)=>({
    queryKey:['calendar-plot-series',url,field.id,a,b,tag(field)],staleTime:Infinity,
    placeholderData:()=>previousSeries.current.get(fieldKeys[i]),
    queryFn:({signal}:{signal:AbortSignal})=>loadChannels(url,field,a,b,scope,signal),
  })),combine:rows=>rows.map(row=>({data:row.data,previous:row.isPlaceholderData,error:row.error?.message}))});
  useEffect(()=>{
    const cache=previousSeries.current;
    for(const key of cache.keys())if(!fieldKeys.includes(key))cache.delete(key);
    results.forEach((row,i)=>{
      if(row.error)cache.delete(fieldKeys[i]);
      else if(row.data && !row.previous)cache.set(fieldKeys[i],row.data);
    });
  },[results,fieldKeys]);
  const curves=useMemo(()=>visibleFields.map((field,i)=>({field,axis:results[i].data?.axis??null,
    groups:results[i].data?.groups??[]})),[visibleFields,results]);
  function choose(ids:string[],scan:ScanScope|null){
    const order={selected:ids,scope:scan};setOrder(order);
    try{sessionStorage.setItem(storage,JSON.stringify(order));}catch{/* the active figure remains available */}
  }
  const plotCount=selected.filter(id=>!id.startsWith('panel:')).length;
  const spatial=fields.data?.spatial ?? [];
  const datasets=fields.data?.baseline_datasets ?? [];
  const panels=[...(datasets.length?[{id:baselinePanel,name:'Базы РСДБ'}]:[]),{id:rulePanel,name:'Граф ограничений'},{id:tablePanel,name:'Таблица условий'},{id:networkPanel,name:'Решение сети GDS'},
    ...(spatial.includes('map')?[{id:mapPanel,name:'Карта станций'}]:[]),...(spatial.includes('orbit')?[{id:orbitPanel,name:'Орбита аппарата'}]:[])]
    .filter(x=>selected.includes(x.id) && (x.id!==networkPanel||props.networkAvailable));
  const toggle=(id:string)=>setOpened(old=>old.includes(id)?old.filter(v=>v!==id):[...old,id]);
  const toolbar=<>
    <button aria-expanded={choosing} onClick={()=>setChoosing(!choosing)}>Выбрать данные</button>
    {plotCount>0 && <button aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>Графики ({plotCount})</button>}
    {panels.map(x=><button key={x.id} aria-expanded={opened.includes(x.id)} onClick={()=>toggle(x.id)}>{x.name}</button>)}
  </>;
  return <section aria-label="Интерактивное расписание">
    <Figure props={props} curves={curves} toolbar={toolbar}>
      {choosing && <ChartPicker fields={fields.data?.fields ?? []} selected={selected} scope={scope} scans={props.actions} loading={fields.isPending}
        network={props.networkAvailable} spatial={spatial} baselines={datasets.length>0} error={fields.error?.message} onApply={(ids,scan)=>{choose(ids,scan);setChoosing(false);
          setOpened(old=>old.filter(id=>ids.includes(id)));if(!ids.some(id=>!id.startsWith('panel:')))setExpanded(false);}}/>}
    </Figure>
    {opened.includes(baselinePanel) && !!datasets.length && <BaselineInspector key={url}
      url={url.replace('/series?','/baselines?')} datasets={datasets}/>}
    {[rulePanel,tablePanel,networkPanel].some(id=>opened.includes(id)) && <SolverInspector address={props.address} step={props.step} variant={props.variant}
      selected={props.selectedGoal} scope={scope} rules={opened.includes(rulePanel)} table={opened.includes(tablePanel)} network={opened.includes(networkPanel)}/>}
    {(opened.includes(mapPanel)||opened.includes(orbitPanel)) && <SpatialPanels url={url.replace('/series?','?')}
      map={opened.includes(mapPanel)} orbit={opened.includes(orbitPanel)} time={props.cursor??props.actions.find(a=>a.id===props.selected)?.start_s??props.range[0]}
      range={props.range} station={props.station} onStation={props.onStation} onTime={props.onPickTime} onScan={props.onScan}/>}
    {visibleFields.map((field,i)=>results[i].error && <p key={field.id} role="alert">{results[i].error}</p>)}
    {visibleFields.map((field,i)=>results[i].data && !curves[i].groups.length && <small key={field.id}>Нет отсчётов для {cleanField(field.label)}</small>)}
    {visibleFields.map((field,i)=>results[i].data?.partial && <small key={field.id}>Часть ряда «{cleanField(field.label)}»</small>)}
  </section>;
}
