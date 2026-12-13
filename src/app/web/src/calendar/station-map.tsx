import {distinctTitles,readableName} from '../presentation.ts';
import {useEffect,useRef,useState} from 'react';
import {Map as GeoMap,Marker,setWorkerCount,setWorkerUrl,type StyleSpecification} from 'maplibre-gl';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url';
import 'maplibre-gl/dist/maplibre-gl.css';
import landUrl from 'world-atlas/land-110m.json?url';
import {feature} from 'topojson-client';
import type {Topology,GeometryCollection} from 'topojson-specification';
import type {FeatureCollection,MultiPolygon,Polygon} from 'geojson';

export type Station={id:string;name:string;lat_deg:number;lon_deg:number;height_m:number;active:string[];active_count:number};
export type Geography={stations:Station[];zones:FeatureCollection<Polygon|MultiPolygon>;time_s:number;epoch_utc:string;
  visits:{start_s:number;id:string;duration_s:number}[];visit_count:number};
type Props={data:Geography;selected:string;pending:boolean;onStation:(id:string)=>void;onScan:(id:string,t:number)=>void};
const fmt=(v:number)=>v.toLocaleString('ru-RU',{maximumFractionDigits:3});

export default function StationMap({data,selected,pending,onStation,onScan}:Props){
  const host=useRef<HTMLDivElement>(null),engine=useRef<GeoMap|null>(null);
  const [ready,setReady]=useState(false),[error,setError]=useState('');
  const latest=useRef({data,onStation});latest.current={data,onStation};
  const markers=useRef(new Map<string,Marker>());
  useEffect(()=>{
    const abort=new AbortController();let alive=true;
    async function init(){
      setWorkerUrl(workerUrl);setWorkerCount(1);
      const resp=await fetch(landUrl,{signal:abort.signal});if(!resp.ok)throw Error('Не удалось прочитать контуры суши');
      const atlas=await resp.json() as Topology<{land:GeometryCollection}>;
      if(!alive)return;
      const geo=latest.current.data;
      const style:StyleSpecification={version:8,sources:{
        land:{type:'geojson',data:feature(atlas,atlas.objects.land)},
        zones:{type:'geojson',data:geo.zones}},
        layers:[{id:'water',type:'background',paint:{'background-color':'#d7ebf2'}},
          {id:'continents',type:'fill',source:'land',paint:{'fill-color':'#edf0df'}},
          {id:'zones',type:'fill',source:'zones',paint:{'fill-color':'#d7a450','fill-opacity':.38}},
          {id:'borders',type:'line',source:'zones',paint:{'line-color':'#8e6327','line-width':1.5}}]};
      const map=new GeoMap({container:host.current!,style,center:[0,20],zoom:0.6,attributionControl:false,
        renderWorldCopies:false,canvasContextAttributes:{antialias:false}});
      engine.current=map;
      map.on('error',e=>{if(alive)setError(e.error.message);});
      map.once('load',()=>{if(alive)setReady(true);});
      const stations=geo.stations;
      if(stations.length && stations.every(s=>s.lon_deg===stations[0].lon_deg && s.lat_deg===stations[0].lat_deg)){
        map.jumpTo({center:[stations[0].lon_deg,stations[0].lat_deg],zoom:2});
      }else if(stations.length>1){
        const lon=stations.map(s=>s.lon_deg),lat=stations.map(s=>s.lat_deg);
        map.fitBounds([[Math.min(...lon),Math.min(...lat)],[Math.max(...lon),Math.max(...lat)]],{padding:50,maxZoom:4,duration:0});
      }
    }
    void init().catch(e=>{if(alive)setError(String(e));});
    const observer=new ResizeObserver(()=>engine.current?.resize());if(host.current)observer.observe(host.current);
    return ()=>{alive=false;abort.abort();observer.disconnect();markers.current.forEach(m=>m.remove());markers.current.clear();engine.current?.remove();engine.current=null;};
  },[]);
  const stations=distinctTitles(data.stations.map(s=>({...s,title:s.name})),'Станция');
  useEffect(()=>{
    const map=engine.current;if(!ready||!map)return;
    for(const station of stations){
      let marker=markers.current.get(station.id);
      if(!marker){
        const pin=document.createElement('button');pin.type='button';pin.className='station-pin';
        pin.title=station.title;pin.setAttribute('aria-label',pin.title);
        pin.onclick=()=>latest.current.onStation(station.id);
        marker=new Marker({element:pin}).setLngLat([station.lon_deg,station.lat_deg]).addTo(map);
        markers.current.set(station.id,marker);
      }
      const el=marker.getElement();el.dataset.active=String(!pending && station.active_count>0);el.setAttribute('aria-pressed',String(selected===station.id));
    }
  },[data,ready,selected,pending]);
  const station=data.stations.find(s=>s.id===selected);
  return <section aria-label="Карта станций"><h4>Карта станций</h4>
    <div ref={host} className="station-map" aria-label="Географическая карта" data-ready={ready}/>
    <small>Суша Natural Earth. Координаты станций ITRS, эллипсоид WGS 84.</small>
    {error&&<p role="alert">{error}</p>}
    {!!stations.length && <label>Станция<select aria-label="Станция на карте" value={station?.id??''} onChange={ev=>onStation(ev.target.value)}>
      <option value="">Все станции</option>{stations.map(s=><option key={s.id} value={s.id}>{s.title}</option>)}</select></label>}
    {station&&<><p>{fmt(station.lat_deg)}° широты, {fmt(station.lon_deg)}° долготы, высота {fmt(station.height_m)} м.</p>
      <p>{pending?'Чтение интервала…':`На ${fmt(data.time_s)} с — ${station.active_count?station.active.map(id=>readableName(id,'Скан')).join(', '):'станция свободна'}.`}</p>
      {!pending&&data.visits.length>0&&<label>Скан станции<select aria-label="Скан станции" value="" onChange={ev=>{
        const a=data.visits.find(r=>r.id===ev.target.value);if(a)onScan(a.id,a.start_s);}}>
        <option value="">Перейти к скану</option>{data.visits.map(a=><option key={a.id} value={a.id}>{readableName(a.id,'Скан')} ({fmt(a.start_s)} с)</option>)}</select></label>}</>}
  </section>;
}
