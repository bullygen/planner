import {diagnosticText} from '../../../../../ide_extension/presentation.cjs';
import {pathError} from './tree.ts';

export type Incoming = {file:File; path:string; text?:string; shared:boolean; saved?:string};

// Personal Git stores UTF-8. Never decode a binary file with replacement characters.
export async function inspectFiles(files:File[], folder:string, shared:boolean) {
  const rows:Incoming[]=[];
  let budget=8*1024**2;
  for (const file of files) {
    const path=(folder?folder+'/':'')+file.name;
    let text:string|undefined;
    if(file.size<=Math.min(budget,512*1024) && !/^(image|audio|video)\//.test(file.type)){
      const buffer=await file.arrayBuffer();
      try{
        const decoded=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(buffer);
        if(!decoded.includes('\0')){text=decoded;budget-=file.size;}
      }catch{ /* The original bytes remain available for the project data catalogue. */ }
    }
    rows.push({file,path,text,shared:shared||text===undefined});
  }
  return rows;
}

export function importIssue(rows:Incoming[], sizes:Record<string,number>, canUpload:boolean) {
  const privatePaths=Object.keys(sizes), seen=new Set<string>();
  let total=Object.values(sizes).reduce((a,b)=>a+b,0), count=0;
  for(const {file,path,text,shared} of rows){
    if(shared&&!canUpload)return diagnosticText('2137_UI_PROJECT_UPLOAD_DENIED: Нет права загружать общие данные проекта.');
    if(!shared&&text===undefined)return diagnosticText('1647_WORKSPACE_FILE_LIMIT: В редактор можно добавить текст UTF-8 до 512 КиБ.');
    if(seen.has(path))return diagnosticText('2067_UI_IMPORT_DUPLICATE_NAMES: Укажите разные имена для выбранных файлов.');
    seen.add(path);
    const issue=pathError(path,shared?[]:privatePaths);
    if(issue)return path+' · '+issue;
    if(!shared){privatePaths.push(path);total+=file.size;count++;}
  }
  if(count && (privatePaths.length>128 || total>8*1024**2))return diagnosticText('1666_WORKSPACE_TREE_LIMIT: Для файлов IDE доступно 128 файлов и 8 МиБ. Выберите «Данные проекта» для больших файлов.');
  return '';
}
