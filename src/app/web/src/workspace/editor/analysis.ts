export type Run = {can_delete?:boolean;job_id:string; revision:string; title:string; created_at:string};
export type Output = {step:string|null; variant:string|null; title:string; description:string; size_bytes?:number};
export type Manual = {manual_schedule:string; revision:string; title:string};
export type Input = {label:string; binary?:boolean; bytes:number; source:
  Pick<Run,'job_id'|'revision'> & Pick<Output,'step'|'variant'> |
  Pick<Manual,'manual_schedule'|'revision'> | {filename:string;sha256:string}};

export function runInput(run:Run, output:Output):Input {
  const {job_id,revision}=run, {step,variant}=output;
  return {source:{job_id,revision,step,variant}, bytes:output.size_bytes??0, binary:output.description==='Файл',
    label:datedTitle(run.title,run.created_at)+' · '+output.title};
}

function sameSource(a:Input['source'], b:Input['source']) {
  if ('filename' in a) return 'filename' in b && a.filename===b.filename && a.sha256===b.sha256;
  if (!('revision' in b) || a.revision!==b.revision) return false;
  if ('manual_schedule' in a) return 'manual_schedule' in b && a.manual_schedule===b.manual_schedule;
  return 'job_id' in b && a.job_id===b.job_id && a.step===b.step && a.variant===b.variant;
}

export function inputAlias(selected:Record<string,Input>,input:Input) {
  for (const [name,value] of Object.entries(selected)) if (sameSource(value.source,input.source)) return name;
  let number=1;
  while (Object.hasOwn(selected,'опыт'+number)) number++;
  return 'опыт'+number;
}

export function validInputName(name:string) {
  return !!name.trim() && !(name in Object.prototype) && !name.startsWith('-')
    && !/[\\\p{Cc}]/u.test(name) && new TextEncoder().encode(name).length<=240
    && name.split('/').every(part=>!['','.','..','.git','.aps'].includes(part.toLowerCase()) && part[1]!==':');
}

const isPath=(input:Input)=>'filename' in input.source || input.binary;
export function inputCall(alias:string,input:Input) {
  return (isPath(input)?'input_path':'read_result')+'('+JSON.stringify(alias)+')';
}

export function analysis(path:string, selected:Record<string,Input>, projectBytes:number) {
  const inputs:Record<string,unknown>={}, results:Record<string,unknown>={};
  let bytes=projectBytes;
  for (const [key,{source,bytes:size}] of Object.entries(selected)) {
    if ('filename' in source) inputs[key]=source;
    else results[key]=source;
    bytes+=size;
  }
  return {files:[path],entrypoint:path,inputs,results,
    outputs:{report:{path:'report.json',media_type:'application/json',max_bytes:1048576,json_schema:true}},
    argv:[],environment:{},seed:42,network:'none',log_bytes:1048576,disk_bytes:Math.min(512*1024**2,32*1024**2+3*bytes)};
}

export function reportLine(name:string,call:string) {
  const value=call.startsWith('input_path(')?call+'.stat().st_size':'summary('+call+')';
  return 'report['+JSON.stringify(name)+'] = '+value;
}

export function example(selected:Record<string,Input>) {
  return template(Object.entries(selected).map(([name,input])=>reportLine(name,inputCall(name,input))));
}

export function template(lines:string[]){
  return ['import json','from planner.client.script import input_path, output_path, read_result','',
    '# Укажите в отчёте нужные метрики. Файлы проекта доступны через input_path.',
    'def summary(value):',
    '    if not isinstance(value, dict):',
    '        return value[:10] if isinstance(value, list) else value',
    '    plan = value.get("schedule", value)',
    '    if isinstance(plan, dict) and "actions" in plan:',
    '        return {"Статус": plan.get("status"), "Действий": len(plan["actions"]),',
    '                "Сумма длительностей, с": sum(a["duration_s"] for a in plan["actions"])}',
    '    return list(value)[:10]',
    '', 'report = {}', ...lines, "output_path('report').write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')",''].join('\n');
}

export function runName(title:string) {
  return title==='workflow'?'Расчёт':title.replace(/^Анализ [0-9]{4}-[0-9]{2}-[0-9]{2}T.*Z$/, 'Анализ');
}

const shortDate=new Intl.DateTimeFormat('ru-RU',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'});
export function runDate(created:string) {
  const date=new Date(created);
  return Number.isNaN(date.valueOf())?'':shortDate.format(date);
}

export function datedTitle(title:string, created:string) {
  return [runName(title),runDate(created)].filter(Boolean).join(' · ');
}
