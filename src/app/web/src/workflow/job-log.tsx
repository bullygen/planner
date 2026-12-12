import {useEffect, useState} from 'react';
import {projectUrl, request} from '../api.ts';
import {readableName} from '../presentation.ts';

const limit = 8192;
type LogPage = {size_bytes:number; data_base64:string};

async function readTail(project:string, job:string) {
  const url = projectUrl(project) + '/jobs/' + encodeURIComponent(job) + '/logs?limit=' + limit;
  let page = await request<LogPage>(url);
  const offset = Math.max(0, page.size_bytes - limit);
  if (offset) page = await request<LogPage>(url + '&offset=' + offset);
  const bytes = Uint8Array.from(atob(page.data_base64), char => char.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

function LogText({project,job}:{project:string;job:string}) {
  const [text,setText] = useState<string>();
  const [error,setError] = useState('');
  useEffect(() => {
    let current = true;
    readTail(project,job).then(value => { if(current) setText(value); },
      reason => { if(current) setError(String(reason)); });
    return () => { current = false; };
  }, [project,job]);
  if (error) return <p role="alert">{error}</p>;
  if (text === undefined) return <p role="status">Загрузка журнала…</p>;
  return text ? <pre>{readableName(text,'Сбой задания')}</pre> : <p>Журнал пуст.</p>;
}

export default function JobLog({project,job}:{project:string;job:string}) {
  const [open,setOpen] = useState(false);
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Конец журнала задания (до 8 КиБ)</summary>
    {open && <LogText key={JSON.stringify([project,job])} project={project} job={job}/>}
  </details>;
}
