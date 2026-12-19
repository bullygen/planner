import {MenuButton} from '../menu-button.tsx';
import Orbit from 'lucide-react/icons/orbit';
import Scan from 'lucide-react/icons/scan';
import {useEffect,useRef,useState} from 'react';
import {distinctTitles,readableName} from '../presentation.ts';
import type * as Cesium from 'cesium';
import 'cesium/Build/Cesium/Widgets/CesiumWidget/CesiumWidget.css';
type Runtime=Pick<typeof Cesium,'BoundingSphere'|'Cartesian3'|'Color'|'HeadingPitchRange'|'Matrix4'|
  'CesiumWidget'|'EllipsoidTerrainProvider'|'ScreenSpaceEventType'|'TileMapServiceImageryProvider'|
  'PointPrimitiveCollection'|'PolylineCollection'|'Material'>;
const folder=import.meta.env.BASE_URL+'cesium/';
let loaded:Promise<Runtime>|undefined;
function load():Promise<Runtime>{
  (window as Window & {CESIUM_BASE_URL?:string}).CESIUM_BASE_URL=folder;
  const entry=folder+'orbit-engine.mjs';
  return loaded??=import(/* @vite-ignore */entry).catch(error=>{loaded=undefined;throw error;});
}
type Sample={t:number;xyz:[number,number,number];segment:number};
export type Track={object:string;title?:string;output:string;source_frame:string;source_unit:string;epoch_utc:string;time_scale:string;frame:string;transform:string;
  direction_itrs:[number,number,number]|null;recorded_links:{action:string;station:string|null;xyz:[number,number,number]}[];provider:string|null;samples:Sample[];cursor_sample_s:number|null;segments_available:boolean;record_count:number};
export default function OrbitView({tracks,time,onTime,trackId,onTrack}:{tracks:Track[];time:number;onTime:(t:number)=>void;trackId:string;onTrack:(id:string)=>void}){
  const host=useRef<HTMLDivElement>(null),widget=useRef<Cesium.CesiumWidget|null>(null),runtime=useRef<Runtime|null>(null);
  const [ready,setReady]=useState(false),[error,setError]=useState('');
  const names=distinctTitles(tracks.map(t=>({id:t.output,title:t.title || (t.object==='spacecraft'?'Аппарат':t.object)})),'Аппарат');
  const track=tracks.find(t=>t.output===trackId)??tracks[0], last=useRef('');
  const cb=useRef(onTime);cb.current=onTime;
  useEffect(()=>{
    let alive=true;
    void load().then(C=>{if(!alive)return;runtime.current=C;
      const w=new C.CesiumWidget(host.current!,{baseLayer:false,terrainProvider:new C.EllipsoidTerrainProvider(),
        skyBox:false,skyAtmosphere:false,scene3DOnly:true,requestRenderMode:true,maximumRenderTimeChange:Infinity,
        contextOptions:{webgl:{antialias:false}},msaaSamples:1});
      widget.current=w;if(w.scene.sun)w.scene.sun.show=false;if(w.scene.moon)w.scene.moon.show=false;w.scene.globe.baseColor=C.Color.fromCssColorString('#578295');
      w.scene.backgroundColor=C.Color.fromCssColorString('#122332');
      w.screenSpaceEventHandler.setInputAction((e:{position:Cesium.Cartesian2})=>{
        const picked=w.scene.pick(e.position);if(typeof picked?.id?.time_s==='number')cb.current(picked.id.time_s);
      },C.ScreenSpaceEventType.LEFT_CLICK);
      void C.TileMapServiceImageryProvider.fromUrl(folder+'Assets/Textures/NaturalEarthII').then(provider=>{
        if(alive){const earth=w.imageryLayers.addImageryProvider(provider);
          earth.contrast=1.2;earth.saturation=1.25;w.scene.requestRender();}
      }).catch(e=>{if(alive)setError(String(e));});
      setReady(true);
    }).catch(e=>{if(alive)setError(String(e));});
    const obs=new ResizeObserver(()=>{widget.current?.resize();widget.current?.scene.requestRender();});if(host.current)obs.observe(host.current);
    return ()=>{alive=false;obs.disconnect();widget.current?.destroy();widget.current=null;};
  },[]);
  function frame(earth:boolean){
    const w=widget.current,C=runtime.current;if(!w||!C||!track?.samples.length)return;
    const points=track.samples.map(s=>C.Cartesian3.fromArray(s.xyz));
    const sphere=C.BoundingSphere.fromPoints(points);
    if(earth)C.BoundingSphere.union(sphere,new C.BoundingSphere(C.Cartesian3.ZERO,6378137),sphere);
    sphere.radius=Math.max(sphere.radius,1000);
    w.camera.viewBoundingSphere(sphere,new C.HeadingPitchRange(0,-1.1,2.9*sphere.radius));w.camera.lookAtTransform(C.Matrix4.IDENTITY);w.scene.requestRender();
  }
  useEffect(()=>{
    const C=runtime.current,w=widget.current;if(!ready||!C||!w||!track)return;
    const markers=w.scene.primitives.add(new C.PointPrimitiveCollection()) as Cesium.PointPrimitiveCollection;
    const lines=w.scene.primitives.add(new C.PolylineCollection()) as Cesium.PolylineCollection;
    let group:Cesium.Cartesian3[]=[];let segment:number|undefined;
    function flush(){if(track.segments_available&&group.length>1)lines.add({positions:group,width:2,material:C!.Material.fromType('Color',{color:C!.Color.CYAN})});group=[];}
    for(const s of track.samples){
      if(segment!==s.segment)flush();segment=s.segment;
      const position=C.Cartesian3.fromArray(s.xyz);group.push(position);
      const selected=s.t===track.cursor_sample_s;
      markers.add({position,id:{time_s:s.t},pixelSize:selected?10:5,color:selected?C.Color.YELLOW:C.Color.CYAN});
    }
    flush();
    const at=track.samples.find(s=>s.t===track.cursor_sample_s);
    if(at){
      const origin=C.Cartesian3.fromArray(at.xyz);
      for(const link of track.recorded_links)lines.add({positions:[origin,C.Cartesian3.fromArray(link.xyz)],width:2,
        material:C.Material.fromType('Color',{color:C.Color.LIGHTGREEN})});
      if(track.direction_itrs){
        const direction=C.Cartesian3.fromArray(track.direction_itrs);
        const length=Math.max(1000,C.BoundingSphere.fromPoints(track.samples.map(s=>C.Cartesian3.fromArray(s.xyz))).radius*.55);
        C.Cartesian3.multiplyByScalar(direction,length,direction);C.Cartesian3.add(origin,direction,direction);
        lines.add({positions:[origin,direction],width:5,material:C.Material.fromType('PolylineArrow',{color:C.Color.ORANGE})});
      }
    }
    if(track.samples.length && last.current!==track.output){frame(true);last.current=track.output;}
    w.scene.requestRender();
    return ()=>{if(!w.isDestroyed()){w.scene.primitives.remove(markers);w.scene.primitives.remove(lines);}};
  },[ready,track]);
  return <section aria-label="Орбита аппарата"><link rel="stylesheet" href={folder+'credits.css'} precedence="cesium"/>
    <h4>Орбита аппарата</h4><div className="orbit-globe" ref={host} data-ready={ready}/>
    {error&&<p role="alert">{error}</p>}
    {track&&<>{tracks.length>1&&<label>Траектория<select value={track.output} onChange={e=>onTrack(e.target.value)}>{names.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}</select></label>}
      <div className="calendar-data-controls"><MenuButton icon={Orbit} label="Земля и траектория" onClick={()=>frame(true)}/><MenuButton icon={Scan} label="Выделенный участок" onClick={()=>frame(false)}/></div>
      <p>{names.find(n=>n.id===track.output)?.title}, {track.source_frame} ({track.source_unit}), пересчёт в {track.frame} (м). Эпоха {track.epoch_utc}.</p>
      {track.direction_itrs&&<small>Стрелка показывает направление телескопа в выбранном отсчёте. Длина условная.</small>}
      {track.recorded_links.length>0&&<p>Связь со станциями — {track.recorded_links.map(l=>readableName(l.station,'Станция')).join(', ')}</p>}
      <small>{track.transform}. Сохранено отсчётов за интервал — {track.record_count}. Интерполяция отключена.</small>
      {track.samples.length>0?<label>Отсчёт<select aria-label="Отсчёт орбиты" value={track.cursor_sample_s??''} onChange={e=>onTime(Number(e.target.value))}>
        {track.samples.map(s=><option key={s.t} value={s.t}>{s.t} с</option>)}</select></label>:<p>В этом интервале нет отсчётов.</p>}
      {track.cursor_sample_s!==null && track.cursor_sample_s!==time && <small>Курсор {time} с. Ближайший отсчёт {track.cursor_sample_s} с.</small>}
    </>}</section>;
}
