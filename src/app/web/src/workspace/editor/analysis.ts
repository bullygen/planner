export type Run = {job_id:string; revision:string; title:string; created_at:string};
export type Output = {step:string|null; variant:string|null; title:string; description:string; size_bytes?:number};
export type Manual = {manual_schedule:string; revision:string; title:string};
export type Input = {label:string; binary?:boolean; bytes:number; source:
  Pick<Run,'job_id'|'revision'> & Pick<Output,'step'|'variant'> |
  Pick<Manual,'manual_schedule'|'revision'> | {filename:string;sha256:string}};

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

export function example(selected:Record<string,Input>) {
  const lines=Object.entries(selected).map(([name,{source,binary}])=>{
    const alias=JSON.stringify(name);
    return 'report['+alias+'] = '+('filename' in source || binary ? 'input_path('+alias+').stat().st_size' :
      'summary(read_result('+alias+'))');
  });
  return ['import json','from planner.client.script import input_path, output_path, read_result','',
    '# Укажите в отчёте нужные метрики. Файлы проекта доступны через input_path.',
    'def summary(value):',
    '    if not isinstance(value, dict):',
    '        return value[:10] if isinstance(value, list) else value',
    '    plan = value.get("schedule", value)',
    '    if isinstance(plan, dict) and "actions" in plan:',
    '        return {"Действий": len(plan["actions"]),',
    '                "Сумма длительностей, с": sum(a["duration_s"] for a in plan["actions"])}',
    '    return list(value)[:10]',
    '', 'report = {}', ...lines, "output_path('report').write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')",''].join('\n');
}

export function datedTitle(title:string, created:string) {
  const name=title.replace(/^Анализ [0-9]{4}-[0-9]{2}-[0-9]{2}T.*Z$/, 'Анализ');
  const date=new Date(created);
  return Number.isNaN(date.valueOf())?name:name+' · '+date.toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit'});
}
