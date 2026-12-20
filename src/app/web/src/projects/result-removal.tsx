import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import {useState} from 'react';
import {useQueryClient} from '@tanstack/react-query';
import Trash2 from 'lucide-react/icons/trash-2';
import {linkFile} from '../workspace/editor/links.ts';
import {projectUrl, request} from '../api.ts';
import {refreshRemoved} from './project-events.ts';

export default function RemoveResult({project,job,revision,title,linked=false}:{
  project:string; job:string; revision:string; title:string; linked?:boolean;
}){
  const [confirm,ask]=useState(false), [busy,wait]=useState(false), [error,setError]=useState('');
  const queries=useQueryClient();
  async function remove() {
    const drafts=queries.getQueriesData<{changes:Record<string,string|null>}>({queryKey:['editor-draft']});
    if (drafts.some(([[,base],draft])=>String(base).startsWith(projectUrl(project)+'/workspaces/') &&
        [linkFile,'script.json'].some(file=>draft?.changes[file]?.includes(job)))) {
      setError(diagnosticText('2142_UI_RESULT_IN_USE: В черновике IDE этот расчёт выбран для скрипта. Сначала отвяжите его и сохраните файлы.'));
      return;
    }
    wait(true);setError('');
    try {
      await request(projectUrl(project)+'/jobs/'+encodeURIComponent(job)+'/result?'+new URLSearchParams({revision}),
        undefined,undefined,'DELETE');
      refreshRemoved(queries,project,job);
    } catch (reason) {setError(reason instanceof Error ? reason.message : String(reason));}
    finally {wait(false);}
  }
  return <span className="result-removal" data-job-id={job}>
    {confirm ? <span role="group" aria-label="Удаление результата">
      Удалить «{title}» со всеми выходными файлами и журналом? Исходный проект сохранится.
      {linked ? <span role="alert">{diagnosticText('2142_UI_RESULT_IN_USE: Сначала отвяжите результат от скрипта и сохраните файлы.')}</span> :
        <button className="result-erase" disabled={busy} onClick={()=>void remove()}>Удалить безвозвратно</button>}
      <button disabled={busy} onClick={()=>{ask(false);setError('');}}>Отмена</button>
      {error && <span role="alert">{error}</span>}
    </span> : <button title={'Удалить результат · '+title} onClick={()=>ask(true)}>
      <Trash2 size={14} aria-hidden="true"/>Удалить результат</button>}
  </span>;
}
