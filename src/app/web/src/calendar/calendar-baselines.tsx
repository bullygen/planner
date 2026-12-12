import {readableName} from '../presentation.ts';
import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { request } from '../api.ts';

type Pair = {a:string;b:string;count:number;rejected:number};
type Receipt = {status?:string;received_at_s:number|null;time_is_upper_bound?:boolean};
type Rejection = {observation:string;baseline?:string[];reason:string;receipts?:Record<string,Receipt>;available_at_s?:number;correlation_ready_s?:number};
type Sample = {observation_id:string;role:string;start_s:number;end_s:number;frequency_hz:number;bandwidth_hz:number;polarization:string;
  delay_s:number;visibility_real:number;visibility_imag:number;correlation_ready_s:number|null;available_at_s:number;time_is_upper_bound?:boolean;receipts:Record<string,Receipt>};
type Page = {pairs:Pair[];records:Sample[];participants:{id:string;instrument:string;band:string;clock_std_s:number;execution:string;orbit_sha256:string|null}[];
  next_offset:number|null;rejections:Rejection[];rejection_count:number;next_rejection_offset:number|null;
  receiver:string;as_of_s:number;model:string|null;clock:string|null;convention:string|null;reasons:Record<string,number>};
const pageSize=12;
const fmt=(value:number)=>value.toLocaleString('ru-RU',{maximumSignificantDigits:8});
const time=(value:number|null|undefined,bounded?:boolean)=>value==null?'—':(bounded?'≤ ':'')+fmt(value);
const reasons:Record<string,string>={recordings_not_available:'К отсечке доступны не все записи', correlation_pending:'Корреляция ещё идёт',
  incompatible_channels:'Несовместимые каналы приёма', no_joint_usable_exposure:'Нет общей пригодной экспозиции', missing_executed_exposure:'Нет подтверждённой экспозиции'};
function arrival(receipt?:Receipt){
  if(!receipt)return '—';
  const status=({DELIVERED:'Доставлена',LATE:'Позже отсечки',UNKNOWN:'Неизвестно'} as Record<string,string>)[receipt.status ?? ''] ?? receipt.status;
  return [status,receipt.received_at_s!=null?time(receipt.received_at_s,receipt.time_is_upper_bound)+' с':''].filter(Boolean).join(', ') || '—';
}

export default function BaselineInspector({url,datasets}:{url:string;datasets:string[]}) {
  const [selected,setSelected]=useState(''),[choice,setChoice]=useState(''),[offset,setOffset]=useState(0);
  const [showRejections,setShowRejections]=useState(false);
  const dataset=datasets.includes(selected)?selected:datasets[0];
  const load=(pair?:Pair,start=0)=>{
    const endpoint=new URL(url,location.origin);
    endpoint.searchParams.set('dataset',dataset);
    endpoint.searchParams.set('limit',String(pageSize));
    endpoint.searchParams.set('offset',String(start));
    if(pair){
      endpoint.searchParams.set('a',pair.a);endpoint.searchParams.set('b',pair.b);
    }
    return request<Page>(endpoint.pathname+endpoint.search);
  };
  const index=useQuery({queryKey:['baseline-index',url,dataset],enabled:!!dataset,queryFn:()=>load(),staleTime:Infinity});
  const pairs=index.data?.pairs ?? [], key=(p:Pair)=>JSON.stringify([p.a,p.b]);
  const pair=pairs.find(p=>key(p)===choice) ?? pairs[0];
  const values=useQuery({queryKey:['baseline-records',url,dataset,pair?.a,pair?.b,offset],enabled:!!dataset && !!index.data && (!!pair || offset>0),
    queryFn:()=>load(pair,offset),staleTime:Infinity});
  const error=index.error ?? values.error;
  const data=pair || offset ? values.data : index.data;
  const rejected=!!data?.rejection_count && (showRejections || !pair?.count);
  const next=rejected ? data?.next_rejection_offset : data?.next_offset;
  const withReceipts=rejected && pair && data?.rejections.some(row=>row.receipts);
  const withClock=rejected && data?.rejections.some(row=>row.correlation_ready_s!=null);
  return <section aria-label="Инспектор базы РСДБ">
    {datasets.length>1 && <label>Набор видностей<select value={dataset} onChange={e=>{setSelected(e.target.value);setChoice('');setOffset(0);setShowRejections(false);}}>
      {datasets.map((id,i)=><option key={id} value={id}>{readableName(id,'Набор '+(i+1))}</option>)}</select></label>}
    {error && <p role="alert">{error.message}</p>}
    {index.isPending && <p role="status">Загрузка баз…</p>}
    {index.data && !pair && <p>Доступных баз нет.</p>}
    {pair && <label>База B−A<select value={key(pair)} onChange={e=>{setChoice(e.target.value);setOffset(0);setShowRejections(false);}}>
      {pairs.map(p=><option key={key(p)} value={key(p)}>{readableName(p.a,'Первый участник')} и {readableName(p.b,'Второй участник')}</option>)}</select></label>}
    {data && pair && <>
      <p>{data.model ?? 'Геометрия недоступна'}, {pair.count} измерений, получатель {readableName(data.receiver,'Приёмник')}, отсечка {fmt(data.as_of_s)} с</p>
      {data.participants.map(p=><div key={readableName(p.id,'Участник')}><strong>{readableName(p.id,'Участник')}</strong>, {readableName(p.instrument,'Прибор')}, {p.band}, σ часов {fmt(p.clock_std_s*1e12)} пс
        <small>, L3 {readableName(p.execution,'Сохранённое исполнение')}{p.orbit_sha256 ? ', орбита из файла SCF' : ''}</small></div>)}
      {data.clock==='native_zero_accumulated_space_clock_at_common_scan_start' && <p>Ход бортовых часов отсчитывается от начала общего скана.</p>}
    </>}
    {data && !!pair?.count && data.rejection_count>0 && <button aria-pressed={rejected}
      onClick={()=>{setShowRejections(!rejected);setOffset(0);}}>Пропущенные сканы ({data.rejection_count})</button>}
    {data && pair && !rejected && <div className="baseline-table-wrap"><table className="result-table"><thead><tr>
        {['Скан','Экспозиция, с','Частота, ГГц','Полоса, Гц','Поляризация','Задержка B−A, с','Re V / Im V, Ян','Приход A / B, с','Обе записи, с','Видность готова, с'].map(h=><th key={h}>{h}</th>)}
      </tr></thead><tbody>{data.records.map((r,i)=><tr key={offset+i}><td>{readableName(r.observation_id,'Скан')}</td><td>{fmt(r.start_s)}–{fmt(r.end_s)}</td>
        <td>{fmt(r.frequency_hz/1e9)}</td><td>{fmt(r.bandwidth_hz)}</td><td>{r.polarization}</td><td>{r.delay_s.toExponential(6)}</td>
        <td>{fmt(r.visibility_real)} / {fmt(r.visibility_imag)}</td><td>{time(r.receipts[pair.a].received_at_s,r.receipts[pair.a].time_is_upper_bound)} / {time(r.receipts[pair.b].received_at_s,r.receipts[pair.b].time_is_upper_bound)}</td>
        <td>{time(r.available_at_s,r.time_is_upper_bound)}</td><td>{time(r.correlation_ready_s,r.time_is_upper_bound)}</td></tr>)}</tbody></table></div>}
    {data && rejected && <div className="baseline-table-wrap"><table className="result-table" aria-label="Пропущенные сканы"><thead><tr>
      <th>Скан</th><th>Причина</th>{withReceipts && pair && <><th>{readableName(pair.a,'Первый участник')}</th><th>{readableName(pair.b,'Второй участник')}</th></>}{withClock && <><th>Обе записи, с</th><th>Готовность корреляции, с</th></>}
    </tr></thead><tbody>{data.rejections.map((row,i)=><tr key={offset+i}><td>{readableName(row.observation,'Скан')}</td><td>{reasons[row.reason] ?? row.reason}</td>
      {withReceipts && pair && <><td>{arrival(row.receipts?.[pair.a])}</td><td>{arrival(row.receipts?.[pair.b])}</td></>}
      {withClock && <><td>{time(row.available_at_s)}</td><td>{time(row.correlation_ready_s)}</td></>}</tr>)}</tbody></table></div>}
    {data && (offset>0 || next!=null) && <><button disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-pageSize))}>Назад</button>
      <button disabled={next==null} onClick={()=>next!=null && setOffset(next)}>Далее</button></>}
  </section>;
}
