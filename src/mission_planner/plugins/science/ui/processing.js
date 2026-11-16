/* Сохранённые каналы обработки: чтение результата без повторного расчёта. */
export function install(host) {
 const {$,state,node,button,api,projectURL,selectObject}=host;
 const supported=o=>o?.type==='DataProduct'&&o.format_id==='science-channel-result-1.0';
 let generation=0;
 async function render(o){
  const ticket=++generation,project=state.projectId;
  const panel=$('processing-result'),rows=$('processing-result-rows'),status=$('processing-result-status');
  panel.hidden=!supported(o);rows.replaceChildren();status.textContent='';if(panel.hidden)return;
  const active=()=>ticket===generation&&state.projectId===project&&state.selected===o;
  status.textContent='Чтение сохранённых результатов…';
  try{
   const report=await api(projectURL('/objects/'+encodeURIComponent(o.name)+'/tasks/science_channels_view'));
   if(!active())return;
   const nominal=report.channels.some(row=>row.workflow_placeholder);
   status.textContent='Обработка завершена.'+(nominal?' Есть номинальные научные каналы: они проверяют прохождение программы, а научные показатели в них не вычислялись.':'');
   const title=(kind,id)=>{const engine=state.catalogue?.engines?.find(item=>item.kind===kind&&item.plugin_id===id);
    return engine?.capabilities?.title||engine?.capabilities?.description?.split('\n')[0]||id;};
   for(const channel of report.channels){
    const row=node('tr');
    row.append(node('td',channel.channel_id),node('td',title('observation',channel.observation)+' → '+title('science',channel.science)));
    row.append(node('td',channel.workflow_placeholder?'Номинальный этап выполнен':channel.status==='VALID'?'Результат модели получен':'Научная оценка не подтверждена'));
    const cell=node('td'),actions=node('div');actions.className='button-row';
    for(const [name,label] of [[channel.dataset_name,'Данные'],[channel.science_name,'Показатели']]){
     const open=button(label,()=>{if(active()&&state.project?.items?.[name])selectObject(name);});
     open.disabled=!state.project?.items?.[name];actions.append(open);
    }
    cell.append(actions);row.append(cell);rows.append(row);
   }
  }catch(error){if(active())status.textContent=error.message;}
 }
 return {renderScience:render,defaultTab:o=>supported(o)?'science':undefined,
  metricLabel(o,key){if(o?.fidelity==='workflow_placeholder'&&key==='processed_records')return 'Обработано записей';}};
}
