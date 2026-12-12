import {useState} from 'react';
import {useProjectInputs, type FileRef} from '../projects/project-inputs.tsx';
import {readableName} from '../presentation.ts';

export default function GeneratorFiles({project,encoded,saved,disabled,change}:
  {project:string;encoded:string;saved:Record<string,unknown>;disabled:boolean;change:(text:string)=>void}) {
  const [name,setName]=useState(''),[selected,setSelected]=useState('');
  const {files,choices}=useProjectInputs(project);
  let inputs:Record<string,FileRef>;
  try {
    inputs=JSON.parse(encoded);
    if(!inputs || Array.isArray(inputs) || typeof inputs!=='object')throw Error();
  } catch {
    return <button disabled={disabled} onClick={()=>change(JSON.stringify(saved))}>Восстановить входные файлы программы</button>;
  }
  const file=choices.find(choice=>choice.reference.sha256===selected);
  return <fieldset disabled={disabled}><legend>Входные файлы</legend>
    {Object.entries(inputs).map(([key,ref])=><p key={key}>{readableName(key,'Вход')}, {
      choices.find(row=>row.reference.sha256===ref?.sha256)?.title ?? 'Файл проекта'}
      <button type="button" onClick={()=>{const next={...inputs};delete next[key];change(JSON.stringify(next));}}>Убрать файл</button></p>)}
    <label>Имя входа программы<input value={name} onChange={event=>setName(event.target.value)}/></label>
    <label>Файл проекта<select value={selected} onChange={event=>setSelected(event.target.value)}>
      <option value="">Выберите файл</option>{choices.map(row=><option key={row.reference.sha256} value={row.reference.sha256}>
        {row.title}, {row.reference.size_bytes} байт</option>)}</select></label>
    {files.error && <p role="alert">{String(files.error)}</p>}
    {files.hasNextPage && <button type="button" onClick={()=>void files.fetchNextPage()}>Ещё файлы</button>}
    <button type="button" disabled={!name.trim() || !file} onClick={()=>{
      if(!file)return;
      change(JSON.stringify({...inputs,[name.trim()]:file.reference}));setName('');setSelected('');
    }}>Назначить файл</button>
  </fieldset>;
}
