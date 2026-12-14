import {linkFile} from './links.ts';
import {useState} from 'react';
import {useQuery} from '@tanstack/react-query';
import {request} from '../../api.ts';
import {inputFilename} from '../../presentation.ts';

type History={commits:{timestamp:number;commit:string}[];next:string|null};
export default function History({base,head,restore}:{base:string;head:string;restore:(path:string,text:string)=>void}){
  const [revision,setRevision]=useState(head);
  const [selected,select]=useState('');
  const [path,setPath]=useState('');
  const history=useQuery({queryKey:['history',base,revision],queryFn:()=>request<History>(base+'/history?revision='+revision)});
  const commit=selected||history.data?.commits[0]?.commit;
  const changes=useQuery({queryKey:['revision',base,commit],enabled:!!commit,
    queryFn:()=>request<{files:Record<string,unknown>}>(base+'/history/'+commit)});
  const paths=Object.keys(changes.data?.files??{}).filter(name=>name!==linkFile);
  const file=path||paths[0];
  const content=useQuery({queryKey:['git-file',base,commit,file],enabled:!!file&&!!commit,
    queryFn:()=>request<{text:string}>(base+'/file?'+new URLSearchParams({path:file,revision:commit!}))});
  const error=history.error||changes.error||content.error;
  function page(value:string){setRevision(value);select('');setPath('');}
  return <section className="editor-merge">
    <select aria-label="Сохранение в Git" value={commit??''} onChange={e=>{select(e.target.value);setPath('');}}>
      {history.data?.commits.map((entry,i)=><option key={entry.commit} value={entry.commit}>
        {i+1}. {new Date(entry.timestamp*1000).toLocaleString()}</option>)}
    </select>
    {history.data?.next && <button onClick={()=>page(history.data!.next!)}>Более ранние</button>}
    {revision!==head && <button onClick={()=>page(head)}>Последние</button>}
    <select aria-label="Сохранённый файл" value={file??''} onChange={e=>setPath(e.target.value)}>
      {paths.map(p=><option key={p} value={p}>{inputFilename(p)}</option>)}
    </select>
    <button disabled={!content.data} onClick={()=>restore(file,content.data!.text)}>Восстановить в черновике</button>
    {error && <p role="alert">{error.message}</p>}
    <pre>{content.data?.text}</pre>
  </section>;
}
