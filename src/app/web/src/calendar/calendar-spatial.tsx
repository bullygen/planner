import {lazy,Suspense} from 'react';
import {useQuery} from '@tanstack/react-query';
import {request} from '../api.ts';
import type {Geography} from './station-map.tsx';
import type {Track} from './orbit-view.tsx';
const StationMap=lazy(()=>import('./station-map.tsx'));
const OrbitView=lazy(()=>import('./orbit-view.tsx'));
type Props={url:string;map:boolean;orbit:boolean;time:number;range:[number,number];station:string;
  onStation:(id:string)=>void;onTime:(t:number)=>void;onScan:(id:string,t:number)=>void};
export function SpatialPanels(p:Props){
  const params=new URLSearchParams(p.url.split('?')[1]);params.set('time_s',String(p.time));
  const base=p.url.split('?')[0]+'/spatial?';
  const mapUrl=base+new URLSearchParams([...params,['layer','map'],['resource_id',p.station]]);
  const orbitUrl=base+new URLSearchParams([...params,['layer','orbit'],['start_s',String(p.range[0])],['end_s',String(p.range[1])]]);
  const map=useQuery({queryKey:['stations',mapUrl],enabled:p.map,placeholderData:old=>old,staleTime:Infinity,queryFn:()=>request<Geography>(mapUrl)});
  const orbit=useQuery({queryKey:['orbit',orbitUrl],enabled:p.orbit,placeholderData:old=>old,staleTime:Infinity,queryFn:()=>request<{tracks:Track[]}>(orbitUrl)});
  return <div aria-busy={map.isFetching||orbit.isFetching}><Suspense fallback={<p>Загрузка представления…</p>}>
    {p.map && (map.data?<StationMap data={map.data} pending={map.isPlaceholderData} selected={p.station} onStation={p.onStation} onScan={p.onScan}/>:<p role={map.error?'alert':'status'}>{map.error?.message??'Загрузка координат…'}</p>)}
    {p.orbit && (orbit.data?<OrbitView tracks={orbit.data.tracks} time={p.time} onTime={p.onTime}/>:<p role={orbit.error?'alert':'status'}>{orbit.error?.message??'Загрузка траектории…'}</p>)}
  </Suspense></div>;
}
