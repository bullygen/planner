import {useQuery} from '@tanstack/react-query';
import {useMemo,useState} from 'react';
import Download from 'lucide-react/icons/download';
import {MenuButton} from '../../menu-button.tsx';
import {request} from '../../api.ts';
import {downloadText} from '../../presentation.ts';

const status={
  unscheduled:'Вне плана',unknown:'Только план',complete:'Выполнено',
  partial:'Частично',not_executed:'Не выполнено',
};
type RequestRow={id:string;source_id:string;required_s:number;scheduled_s:number;executed_s:number|null;
  sessions:number[];status:keyof typeof status};
type Source={id:string;title:string;requests:number;scheduled:number;completed:number|null;executed_s:number|null};
type Visit={number:number;source_id:string;request_id:string;goal_id:string;action_id:string;start_s:number;duration_s:number;
  executed:boolean|null;resources:string[]};
type Report={executions:number;source:{plan:string;revision:string};epoch_utc:string;requests:RequestRow[];sources:Source[];sessions:Visit[];
  summary:{completed_requests:number|null;scheduled_requests:number;requests:number;executed_sessions:number|null;sessions:number;
    observed_sources:number|null;sources:number;requested_sources:number}};
const seconds=(n:number|null)=>n===null?'—':n.toLocaleString('ru-RU',{maximumFractionDigits:6});
const counts=(n:number|null,total:number)=> (n??'—')+' из '+total;
const sections={requests:'Задания',sources:'Источники',sessions:'Сеансы'};
type Section=keyof typeof sections;

function table(data:Report, section:Section){
  const titles=new Map(data.sources.map(r=>[r.id,r.title]));
  function source(id:string){ const title=titles.get(id); return title && title!==id ? title+' ('+id+')' : id; }
  if(section==='requests')return data.requests.map(r=>({id:r.id,parent:r.source_id,
    cells:[r.id,source(r.source_id),status[r.status],r.sessions.join(', ')||'—',
      seconds(r.required_s),seconds(r.scheduled_s),seconds(r.executed_s)]}));
  if(section==='sources')return data.sources.map(r=>({id:r.id,parent:null,
    cells:[source(r.id),r.requests,r.scheduled,r.completed??'—',seconds(r.executed_s)]}));
  return data.sessions.map(r=>({id:r.action_id,parent:r.request_id,
    cells:[r.number,seconds(r.start_s),source(r.source_id),r.request_id,r.goal_id,r.resources.join(', '),
      seconds(r.duration_s),r.executed===null?'—':r.executed?'Да':'Нет']}));
}

export default function ObservationReport({url}:{url:string}){
  const [section,show]=useState<Section>('requests');
  const [filter,search]=useState(''),[page,move]=useState(0);
  const [exact,focus]=useState<string>();
  const query=useQuery({queryKey:['observation-report',url],queryFn:()=>request<Report>(url),staleTime:60000});
  const rows=useMemo(()=>query.data?table(query.data,section):[],[query.data,section]);
  if(query.error)return <p role="alert">{query.error.message}</p>;
  if(!query.data)return <p>Чтение каталога…</p>;
  const data=query.data, s=data.summary;
  function select(key:Section,value?:string){show(key);search('');focus(value);move(0);}
  const headings={requests:['Задание','Источник','Состояние','Сеансы','Запрошено, с','В плане, с','Выполнено, с'],
    sources:['Источник','Заданий','В плане','Выполнено','Время L3, с'],
    sessions:['№','Начало, с','Источник','Задание','Цель L2','Ресурсы','Длительность, с','Исполнен L3']}[section];
  const term=filter.trim().toLocaleLowerCase();
  const matches=rows.filter(({parent,cells})=>
    (exact===undefined || parent===exact) && (!term || cells.join(' ').toLocaleLowerCase().includes(term)));
  const count=Math.max(1,Math.ceil(matches.length/50));
  return <section className="observation-report" aria-label="Исполнение каталога">
    <div className="progress-summary">
      <span>Выполнено заданий <strong>{counts(s.completed_requests,s.requests)}</strong></span>
      <span>В плане <strong>{counts(s.scheduled_requests,s.requests)}</strong></span>
      <span>Исполнено сеансов <strong>{counts(s.executed_sessions,s.sessions)}</strong></span>
      <span>Наблюдалось источников <strong>{counts(s.observed_sources,s.requested_sources)}</strong> заявленных</span>
    </div>
    <p>Эпоха {data.epoch_utc} · В каталоге {s.sources} источников. {data.executions===1
      ? 'Выполнение учитывает длительность действий L3. Качество измерений оценивается отдельно.'
      : (data.executions?'Есть несколько исполнений L3.':'Нет сохранённого исполнения L3.')+' Прочерк означает, что подтверждения нет.'}</p>
    <div className="goals-toolbar">
      {(Object.keys(sections) as Section[]).map(key=><button key={key} aria-pressed={section===key}
        onClick={()=>select(key)}>{sections[key]}</button>)}
      {exact!==undefined && <button onClick={()=>select(section)} aria-label="Снять фильтр">
        {section==='requests'?'Источник '+exact:'Задание '+exact} ×</button>}
      <label>Поиск в таблице<input type="search" value={filter} onChange={e=>{search(e.target.value);move(0);}}/></label>
      <MenuButton icon={Download} label="Скачать весь каталог JSON"
        onClick={()=>downloadText('observations.json',JSON.stringify(data,null,2),'application/json')}/>
    </div>
    <div className="goals-table-scroll"><table><caption>{sections[section]}, найдено {matches.length}</caption>
      <thead><tr>{headings.map(h=><th key={h}>{h}</th>)}</tr></thead>
      <tbody>{matches.slice(page*50,page*50+50).map(({id,cells})=><tr key={id}>{cells.map((cell,j)=><td key={j}>
        {!j && section!=='sessions' ? <button title={section==='requests'?'Показать сеансы':'Показать задания'}
          onClick={()=>select(section==='requests'?'sessions':'requests',id)}>{cell}</button>:cell}
      </td>)}</tr>)}</tbody>
    </table></div>
    {count>1 && <footer><button disabled={!page} onClick={()=>move(page-1)}>Предыдущие 50</button>
      {page+1} из {count}<button disabled={page+1>=count} onClick={()=>move(page+1)}>Следующие 50</button></footer>}
  </section>;
}
