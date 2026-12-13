import {lazy,Suspense} from 'react';
import {useQuery} from '@tanstack/react-query';
import {request} from '../api.ts';
import {useCalendarFields} from './calendar-picker.tsx';
import type {Geography} from './station-map.tsx';
import type {Track} from './orbit-view.tsx';
const StationMap=lazy(()=>import('./station-map.tsx'));
const OrbitView=lazy(()=>import('./orbit-view.tsx'));
type Props={address:string;step:string|null;variant?:string;time:number;range:[number,number];station:string;track:string;onTrack:(id:string)=>void;
  onStation:(id:string)=>void;onTime:(t:number)=>void;onScan:(id:string,t:number)=>void};
export function SpatialPanels(p:Props){
  const {params,fields}=useCalendarFields(p);
  const layers=fields.data?.spatial ?? [];
  params.set('time_s',String(p.time));
  const base=p.address+'/spatial?';
  const mapUrl=base+new URLSearchParams([...params,['layer','map'],['resource_id',p.station]]);
  const orbitUrl=base+new URLSearchParams([...params,['layer','orbit'],['start_s',String(p.range[0])],['end_s',String(p.range[1])]]);
  const map=useQuery({queryKey:['stations',mapUrl],enabled:layers.includes('map'),placeholderData:old=>old,staleTime:Infinity,queryFn:()=>request<Geography>(mapUrl)});
  const orbit=useQuery({queryKey:['orbit',orbitUrl],enabled:layers.includes('orbit'),placeholderData:old=>old,staleTime:Infinity,queryFn:()=>request<{tracks:Track[]}>(orbitUrl)});
  if(fields.error)return <p role="alert">{fields.error.message}</p>;
  if(fields.isPending)return <p role="status">Загрузка данных расчёта…</p>;
  if(!layers.length)return <p>Для этого расчёта нет координат станций или траектории.</p>;
  return <>
    <p>Время {p.time} с. Интервал {p.range[0]}–{p.range[1]} с.</p>
    <div className="spatial-views" aria-busy={map.isFetching||orbit.isFetching}>
      {layers.includes('map') && <Suspense fallback={<p>Загрузка карты…</p>}>
        {map.error ? <p role="alert">{map.error.message}</p> : map.data ?
          <StationMap data={map.data} pending={map.isPlaceholderData} selected={p.station} onStation={p.onStation} onScan={p.onScan}/> :
          <p role="status">Загрузка координат…</p>}
      </Suspense>}
      {layers.includes('orbit') && <Suspense fallback={<p>Загрузка орбиты…</p>}>
        {orbit.error ? <p role="alert">{orbit.error.message}</p> : orbit.data ?
          <div hidden={orbit.isPlaceholderData}>{orbit.data.tracks.length ?
            <OrbitView tracks={orbit.data.tracks} time={p.time} onTime={p.onTime} trackId={p.track} onTrack={p.onTrack}/> :
            <p>Для этого расчёта нет траектории.</p>}</div> :
          <p role="status">Загрузка траектории…</p>}
      </Suspense>}
    </div>
  </>;
}
