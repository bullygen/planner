import {diagnosticText} from '../../../../../ide_extension/presentation.cjs';
export type Entry = {path:string; name:string; level:number; folder:boolean};
export const parent = (path:string) => path.slice(0, Math.max(0,path.lastIndexOf('/')));
export const filename = (path:string) => path.slice(path.lastIndexOf('/') + 1);

const order = new Intl.Collator('ru',{numeric:true});
export function rows(paths:string[], collapsed:ReadonlySet<string>):Entry[]{
  const groups = new Map<string,Entry[]>();
  function add(path:string,folder:boolean){
    const dir=parent(path);
    if(!groups.has(dir)){
      groups.set(dir,[]);
      if(dir) add(dir,true);
    }
    groups.get(dir)!.push({path,folder,name:filename(path),level:path.split('/').length});
  }
  for(const path of paths) add(path,false);
  const visible:Entry[]=[];
  function walk(dir:string){
    const list=groups.get(dir) ?? [];
    list.sort((a,b)=>Number(b.folder)-Number(a.folder) || order.compare(a.name,b.name));
    for(const entry of list){
      visible.push(entry);
      if(entry.folder && !collapsed.has(entry.path)) walk(entry.path);
    }
  }
  walk('');
  return visible;
}

function exists(path:string,paths:string[]){
  return paths.some(p=>p===path || p.startsWith(path+'/'));
}

export function pathError(path:string, paths:string[]):string{
  if(!path.trim() || path in Object.prototype || /^[-/]|[\\\x00-\x1f\x7f]/.test(path) ||
      path.split('/').some(part=>['','.','..','.git','.aps','.aps-editor'].includes(part.toLowerCase())))
    return diagnosticText('1656_WORKSPACE_PATH_INVALID: Введите относительное имя файла, например расчёты/опыт.py.');
  if(new TextEncoder().encode(path).length>240) return diagnosticText('1656_WORKSPACE_PATH_INVALID: Сократите путь до 240 байт UTF-8.');
  if(exists(path,paths)) return diagnosticText('1985_UI_FILE_NAME_TAKEN: Такое имя уже занято.');
  if(paths.some(p=>path.startsWith(p+'/'))) return diagnosticText('1656_WORKSPACE_PATH_INVALID: В этом пути уже есть файл с именем папки.');
  return '';
}

export function copyName(path:string,paths:string[]){
  const dot=path.lastIndexOf('.');
  const end=dot>path.lastIndexOf('/')+1 ? dot : path.length;
  for(let n=1;;n++){
    const name=path.slice(0,end)+'_copy'+(n>1?'_'+n:'')+path.slice(end);
    if(!exists(name,paths)) return name;
  }
}
