import {useState} from 'react';
import {useInfiniteQuery} from '@tanstack/react-query';
import {request} from './api.ts';

type Outcome={structural_feasible:boolean|null;simulation_success:boolean|null;wall_s:number|null;
  objectives:Record<string,number>|null;objective_units:Record<string,string>|null;error:string|null;
  fallback:{used:boolean;reason:string|null}|null;violations:string[];initial_status?:string;repairs?:number;verification_wall_s?:number|null};
type Page={role:string;model_hash:string;dataset_hash:string;passed:boolean|null;gates:Record<string,boolean>;method_labels?:Record<string,string>;
  rows:{split:string;family:string;instance:string;methods:Record<string,Outcome>}[];next_offset:number|null};
const methodNames:Record<string,string>={learned:'Transformer',gds:'GDS',previous:'Прежняя модель'};
const gates:Record<string,string>={enough_test_families:'Объём тестовых семейств',no_observed_hidden_physical_failure:'Физические отказы',
  failure_noninferiority:'Неухудшение по отказам',cost_improvement:'Сокращение времени',uses_learned_planning:'Участие модели',
  ranking_useful:'Качество ранжирования',ood_fallback:'Возврат на OOD',structural_feasibility:'Допустимость расписания',
  measured_model_diagnostics:'Покрытие измерениями',complete_gds_diagnostics:'Полнота диагностики GDS'};
const yesNo=(v:boolean|null)=>v===true?'Да':v===false?'Нет':'Нет оценки';
const value=(v:number|null)=>v==null?'—':v.toLocaleString('ru-RU',{maximumSignificantDigits:6});

export default function BenchmarkResult({jobUrl,step}:{jobUrl:string;step:string|null}){
  const [open,setOpen]=useState(false);
  const result=useInfiniteQuery({queryKey:['benchmark',jobUrl,step],enabled:open,initialPageParam:0,
    queryFn:({pageParam})=>{
      const p=new URLSearchParams({offset:String(pageParam),limit:'20'});
      if(step!==null)p.set('step',step);
      return request<Page>(jobUrl+'/benchmark?'+p);
    },getNextPageParam:page=>page.next_offset ?? undefined});
  const first=result.data?.pages[0];
  return <details open={open} onToggle={e=>setOpen(e.currentTarget.open)}><summary>Сравнение методов{step && ' · '+step}</summary>
    {open && <section aria-label="Сравнение методов на контрольных задачах">
      {result.isPending && <p role="status">Загрузка результатов сравнения…</p>}
      {result.error && <p role="alert">{String(result.error)}</p>}
      {first && <>
        <p><strong>{first.passed===true?'Критерии сравнения пройдены':first.passed===false?'Критерии сравнения не пройдены':'Допуск неизвестен'}</strong> · {first.role.toUpperCase()}</p>
        <details><summary>Критерии и происхождение</summary>
          <p>Веса · <code>{first.model_hash}</code><br/>Датасет · <code>{first.dataset_hash}</code></p>
          <ul>{Object.entries(first.gates).map(([name,ok])=><li key={name}>{gates[name] ?? name} · {yesNo(ok)}</li>)}</ul>
        </details>
        {first.rows.length>0 && <div className="baseline-table-wrap"><table className="result-table">
          <thead><tr>{['Семейство','Метод','План L2','Исполнение L3','Критерии','Время, с','Диагностика'].map(s=><th key={s}>{s}</th>)}</tr></thead>
          <tbody>{result.data!.pages.flatMap(p=>p.rows.flatMap(r=>Object.entries(r.methods).map(([id,m])=>
            <tr key={r.instance+id}><td>{r.family}<br/>{r.split}</td><td>{first.method_labels?.[id] ?? methodNames[id] ?? id}</td>
              <td>{yesNo(m.structural_feasible)}</td><td>{yesNo(m.simulation_success)}</td>
              <td>{m.objectives ? Object.entries(m.objectives).map(([k,v])=><div key={k}>{k} · {value(v)} {m.objective_units?.[k]}</div>):'—'}</td>
              <td>{value(m.wall_s)}{m.verification_wall_s!=null && <small>Проверка · {value(m.verification_wall_s)} с</small>}</td>
              <td>{[m.fallback?.used?'Возврат к GDS · '+(m.fallback.reason ?? 'причина неизвестна'):'',
                m.repairs?'Исходное предложение: '+m.initial_status+' · ремонт GDS':'',m.error,...m.violations].filter(Boolean).join(' · ') || '—'}</td></tr>)))}</tbody>
        </table></div>}
        {result.hasNextPage && <button onClick={()=>void result.fetchNextPage()}>Ещё семейства</button>}
      </>}
    </section>}
  </details>;
}
