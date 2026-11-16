/* L3/L4: сравнение сохранённых ансамблей, включая spacecraft §33 и svlbi §26.
   Новому прибору достаточно того же контракта сводки; core UI не меняется. */
export function install(host) {
 const {$,state,node,bind,api,projectURL,formatMetric}=host;
 let generation=0,offset=0;
 const selected=()=>state.selected;
 const supported=o=>['PlanEvaluation','EnsembleResult'].includes(o?.type);
 const text=value=>value===null||value===undefined?'—':formatMetric(value);
 function clear(){
  generation++;offset=0;
  $('failure-comparison-rows').replaceChildren();$('failure-comparison-page').textContent='';
  $('failure-comparison-metric').replaceChildren();$('failure-comparison-metric').disabled=true;
  $('failure-comparison-prev').disabled=true;$('failure-comparison-next').disabled=true;
  $('failure-comparison-load').disabled=false;
 }
 function reset(o){
  clear();const panel=$('failure-comparison');panel.hidden=!supported(o);
  const source=$('failure-comparison-source');source.replaceChildren();
  $('failure-comparison-source-label').hidden=o?.type!=='PlanEvaluation';
  $('failure-comparison-message').textContent=supported(o)?'Нажмите «Показать сравнение», чтобы прочитать сохранённые результаты.':'';
  if(o?.type!=='PlanEvaluation')return;
  const embedded=node('option','Из выбранной оценки');embedded.value='';source.append(embedded);source.value='';
  for(const item of Object.values(state.project?.items||{})){
   if(item.type!=='EnsembleResult'||!o.schedule?.checked_hash||item.schedule_hash!==o.schedule.checked_hash)continue;
   const option=node('option',item.name);option.value=item.name;source.append(option);
  }
 }
 async function load(next=0,metric=''){
  const object=selected(),project=state.projectId,source=$('failure-comparison-source').value;
  if(!supported(object))return;
  const ticket=++generation,active=()=>ticket===generation&&selected()===object&&state.projectId===project;
  for(const key of ['load','prev','next','metric'])$('failure-comparison-'+key).disabled=true;
  $('failure-comparison-rows').replaceChildren();$('failure-comparison-page').textContent='';
  $('failure-comparison-message').textContent='Чтение сохранённой сводки…';
  let query='?offset='+next+'&limit=20';
  if(object.type==='PlanEvaluation'&&source)query+='&ensemble_name='+encodeURIComponent(source);
  if(metric)query+='&metric='+encodeURIComponent(metric);
  try{
   const result=await api(projectURL('/objects/'+encodeURIComponent(object.name)+'/tasks/failure_comparison'+query));
   if(!active())return;
   offset=result.offset;
   if(result.status!=='recorded'){
    $('failure-comparison-message').textContent=result.reason;
    $('failure-comparison-metric').replaceChildren();return;
   }
   const control=$('failure-comparison-metric');control.replaceChildren();
   for(const item of result.metrics){const option=node('option',item.name+' · '+item.metric+' ('+item.unit+')');option.value=item.name;control.append(option);}
   control.value=result.selected_metric?.name||'';control.disabled=!result.metrics.length;
   const finite=result.method==='finite_weighted_event_scenarios';
   $('failure-comparison-message').textContent=(finite?
    'Заданные события: успех означает подтверждённое восстановление; доверительный интервал не рассчитывается.':
    'Страты Monte Carlo: интервалы относятся к условному успеху каждой страты.'+
    (result.confidence===null||result.confidence===undefined?'':' Совместный доверительный уровень: '+text(result.confidence)+'.'))+
    (result.selected_metric?' Показаны средние парных оценок, '+result.selected_metric.unit+'. Положительная потеря означает ухудшение.':' Научные сравнения не были заданы.')+
    ' «—» означает отсутствие оценки; неполные пары не заменяются нулём.';
   for(const row of result.rows){
    const status=row.status_counts[finite?'repair_success':'success'];
    const count=key=>{const s=row.status_counts[key];return s.known?s.successes+' / '+s.known:'—';};
    const loss=row.science,element=node('tr');
    element.append(node('td',row.name),node('td',text(row.probability)),
     node('td',status.successes+' / '+status.known+' / '+row.samples),
     node('td',row.conditional_success_interval?.map(text).join(' … ')||'—'),
     node('td',count('execution_success')),node('td',count('observation_success')),
     node('td',text(loss?.reference_mean)),node('td',text(loss?.realized_mean)),node('td',text(loss?.signed_loss_mean)),
     node('td',loss?loss.paired_samples+' / '+loss.samples:'—'),
     node('td',Object.entries(row.failure_counts).map(([code,n])=>code+': '+n).join('; ')||'—'));
    $('failure-comparison-rows').append(element);
   }
   $('failure-comparison-page').textContent=result.total?'Сценарии '+(offset+1)+'–'+Math.min(offset+result.limit,result.total)+' из '+result.total:'Сценарии отсутствуют';
   $('failure-comparison-prev').disabled=offset===0;$('failure-comparison-next').disabled=offset+result.limit>=result.total;
  }catch(error){if(active()){$('failure-comparison-message').textContent=error.message;$('failure-comparison-metric').replaceChildren();}}
  finally{if(active())$('failure-comparison-load').disabled=false;}
 }
 bind('failure-comparison-load',()=>load(0));
 bind('failure-comparison-prev',()=>load(Math.max(0,offset-20),$('failure-comparison-metric').value));
 bind('failure-comparison-next',()=>load(offset+20,$('failure-comparison-metric').value));
 bind('failure-comparison-metric',()=>load(0,$('failure-comparison-metric').value),'change');
 bind('failure-comparison-source',()=>{clear();$('failure-comparison-message').textContent='Нажмите «Показать сравнение» для выбранной оценки.';},'change');
 return {renderScience:reset,renderSelection:reset,
  operations:{failure_comparison:'Сравнить сохранённые сценарии отказов'},
  operationAllowed(key,o){if(key==='failure_comparison')return supported(o);}};
}
