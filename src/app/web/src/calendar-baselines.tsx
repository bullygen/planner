import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { request } from './api.ts';

type Pair = {a:string;b:string;count:number;rejected:number};
type Sample = {observation_id:string;role:string;start_s:number;end_s:number;frequency_hz:number;bandwidth_hz:number;polarization:string;
  delay_s:number;visibility_real:number;visibility_imag:number;correlation_ready_s:number|null;available_at_s:number;receipts:Record<string,{received_at_s:number}>};
type Page = {pairs:Pair[];records:Sample[];participants:{id:string;instrument:string;band:string;clock_std_s:number;execution:string;orbit_sha256:string|null}[];
  next_offset:number|null;receiver:string;as_of_s:number;model:string|null;clock:string|null;convention:string|null;reasons:Record<string,number>};
const pageSize=12;
const fmt=(value:number)=>value.toLocaleString('ru-RU',{maximumSignificantDigits:8});

export default function BaselineInspector({url,datasets}:{url:string;datasets:string[]}) {
  const [selected,setSelected]=useState(''),[choice,setChoice]=useState(''),[offset,setOffset]=useState(0);
  const dataset=datasets.includes(selected)?selected:datasets[0];
  const load=(pair?:Pair)=>{
    const endpoint=new URL(url,location.origin);
    endpoint.searchParams.set('dataset',dataset);
    endpoint.searchParams.set('limit',String(pageSize));
    if(pair){
      endpoint.searchParams.set('a',pair.a);endpoint.searchParams.set('b',pair.b);
      endpoint.searchParams.set('offset',String(offset));
    }
    return request<Page>(endpoint.pathname+endpoint.search);
  };
  const index=useQuery({queryKey:['baseline-index',url,dataset],enabled:!!dataset,queryFn:()=>load(),staleTime:Infinity});
  const pairs=index.data?.pairs ?? [], key=(p:Pair)=>JSON.stringify([p.a,p.b]);
  const pair=pairs.find(p=>key(p)===choice) ?? pairs[0];
  const values=useQuery({queryKey:['baseline-records',url,dataset,pair?.a,pair?.b,offset],enabled:!!pair,
    queryFn:()=>load(pair),staleTime:Infinity});
  const error=index.error ?? values.error;
  const data=values.data;
  return <section aria-label="Инспектор базы РСДБ">
    {datasets.length>1 && <label>Набор видностей<select value={dataset} onChange={e=>{setSelected(e.target.value);setChoice('');setOffset(0);}}>
      {datasets.map(id=><option key={id}>{id}</option>)}</select></label>}
    {error && <p role="alert">{error.message}</p>}
    {index.isPending && <p role="status">Загрузка баз…</p>}
    {index.data && !pair && <p>Доступных баз нет. {Object.keys(index.data.reasons).join(', ')}</p>}
    {pair && <label>База B−A<select value={key(pair)} onChange={e=>{setChoice(e.target.value);setOffset(0);}}>
      {pairs.map(p=><option key={key(p)} value={key(p)}>{p.a} → {p.b}</option>)}</select></label>}
    {data && pair && <>
      <p>{data.model ?? 'Геометрия недоступна'} · {pair.count} измерений · получатель {data.receiver} · отсечка {fmt(data.as_of_s)} с</p>
      {data.participants.map(p=><div key={p.id}><strong>{p.id}</strong> · {p.instrument} · {p.band} · σ часов {fmt(p.clock_std_s*1e12)} пс
        <small> · L3 {p.execution}{p.orbit_sha256 ? ' · SCF '+p.orbit_sha256.slice(0,12) : ''}</small></div>)}
      {data.clock==='native_zero_accumulated_space_clock_at_common_scan_start' && <p>Ход бортовых часов отсчитывается от начала общего скана.</p>}
      <div className="baseline-table-wrap"><table className="result-table"><thead><tr>
        {['Скан','Экспозиция, с','Частота, ГГц','Полоса, Гц','Поляризация','Задержка B−A, с','Re V / Im V, Ян','Приход A / B, с','Обе записи, с','Видность готова, с'].map(h=><th key={h}>{h}</th>)}
      </tr></thead><tbody>{data.records.map((r,i)=><tr key={offset+i}><td>{r.observation_id}</td><td>{fmt(r.start_s)}–{fmt(r.end_s)}</td>
        <td>{fmt(r.frequency_hz/1e9)}</td><td>{fmt(r.bandwidth_hz)}</td><td>{r.polarization}</td><td>{r.delay_s.toExponential(6)}</td>
        <td>{fmt(r.visibility_real)} / {fmt(r.visibility_imag)}</td><td>{fmt(r.receipts[pair.a].received_at_s)} / {fmt(r.receipts[pair.b].received_at_s)}</td>
        <td>{fmt(r.available_at_s)}</td><td>{r.correlation_ready_s==null?'Не задано':fmt(r.correlation_ready_s)}</td></tr>)}</tbody></table></div>
      {Object.entries(data.reasons).map(([reason,n])=><p key={reason}>{reason} · {n}</p>)}
      {(offset>0 || data.next_offset!==null) && <><button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-pageSize))}>Назад</button>
        <button disabled={data.next_offset===null} onClick={()=>setOffset(data.next_offset!)}>Далее</button></>}
    </>}
  </section>;
}
