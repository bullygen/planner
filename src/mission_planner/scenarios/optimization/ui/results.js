/* Один результат L1 для всех алгоритмов; выбор вызывает существующую операцию MSB. */
export function install(host) {
 const {$,state,node,button,bind,formatMetric,canWrite,runOperation}=host;
 let current=null,generation=0;
 const system=o=>o?.type==='DataProduct' && ['experiment-system-1.0','experiment-bindings-1.0'].includes(o.format_id);
 const definition=o=>o?.format_id==='experiment-bindings-1.0'?o.data?.system:o?.data;
 function render(o,page=0,criterion='') {
  current=o;const ticket=++generation,project=state.projectId;
  const supported=o?.type==='OptimizationResult' && ['pareto','extrema'].includes(o.mode);
  $('optimization-results').hidden=!supported;
  for(const id of ['optimization-rows','optimization-head','optimization-pages'])$(id).replaceChildren();
  if(!supported)return;
  const options=o.mode==='extrema'?Object.keys(o.results || {}).filter(key=>Array.isArray(o.results[key]?.front)):[];
  const select=$('optimization-criterion');select.replaceChildren();
  for(const key of options){const option=node('option',key);option.value=key;select.append(option);}
  criterion=options.includes(criterion)?criterion:options[0] || '';
  select.value=criterion;$('optimization-criterion-label').hidden=o.mode!=='extrema';
  const raw=o.mode==='extrema'?o.results?.[criterion]:o.results;
  const summary=Array.isArray(raw?.front)?raw:null;
  const points=summary?.front || [], metadata=o.provenance?.system_design;
  $('optimization-summary').textContent=summary
    ? 'Вычислено вариантов: '+summary.evaluation_count+'. Допустимых: '+summary.feasible_count+'. На фронте: '+points.length+'. '+
      (metadata?'Выбор сохраняет отдельный состав и физические входы. Исходный опыт остаётся доступен.':'Показатели относятся к выполненным оценкам.')
    : 'Сохранённая сводка не загружена. Загрузите данные выбранного объекта.';
  const variables=metadata?.variables?.map(row=>row.name) || [...new Set(points.flatMap(row=>Object.keys(row.values || {})))];
  const objectives=Object.keys(summary?.objective_units || {}), columns=[{title:'Вариант',value:(_,index)=>String(index+1)}];
  const number=value=>value==null?'—':typeof value==='boolean'?(value?'Да':'Нет'):formatMetric(value);
  for(const key of variables){const unit=metadata?.descriptions?.[key]?.unit;
    columns.push({title:key+(unit?', '+unit:''),value:row=>number(row.values?.[key])});}
  for(const key of objectives){const spec=metadata?.objectives?.find(item=>item.name===key);
    columns.push({title:(spec?.title || key)+', '+summary.objective_units[key]+(spec?.direction==='max'?' · больше лучше':spec?.direction==='min'?' · меньше лучше':''),value:row=>number(row.objectives?.[key])});}
  for(const column of columns)$('optimization-head').append(node('th',column.title));
  if(metadata)$('optimization-head').append(node('th','Выбор варианта'));
  const size=20,start=page*size;
  for(const [offset,row] of points.slice(start,start+size).entries()){
    const index=start+offset,tr=node('tr');
    for(const column of columns){const td=node('td',column.value(row,index));td.dataset.label=column.title;tr.append(td);}
    if(metadata){const td=node('td'),actions=node('div');td.dataset.label='Выбор варианта';actions.className='button-row';
      const choose=button('Выбрать вариант',async()=>{
        if(current!==o || ticket!==generation || state.projectId!==project || !canWrite())return;
        choose.disabled=true;
        try{await runOperation('select_experiment_design',o.name,{index,...(o.mode==='extrema'?{objective:criterion}:{})});}
        finally{if(current===o && ticket===generation && state.projectId===project)choose.disabled=!canWrite();}
      });choose.disabled=!canWrite();choose.dataset.designIndex=String(index);actions.append(choose);td.append(actions);tr.append(td);}
    $('optimization-rows').append(tr);
  }
  if(summary && !points.length)$('optimization-summary').textContent+=' Допустимых точек для выбора нет.';
  if(page>0)$('optimization-pages').append(button('Предыдущие',()=>render(o,page-1,criterion)));
  if(start+size<points.length)$('optimization-pages').append(button('Следующие',()=>render(o,page+1,criterion)));
 }
 bind('optimization-criterion',()=>render(current,0,$('optimization-criterion').value),'change');
 return {renderSelection:o=>render(o),renderScience:o=>render(o),
  operations:{optimize_experiment_system:'Подобрать варианты опыта',evaluate_experiment_system:'Рассчитать опыт'},
  operationAllowed(key,o){
    if(key==='select_experiment_design')return false;
    if(key==='optimize_experiment_system')return system(o) && !!definition(o)?.optimization;
  },
  operationAttributes(key,o){if(system(o) && ['optimize_experiment_system','evaluate_experiment_system'].includes(key))return {};},
 };
}
