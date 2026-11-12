/* Первый экран результата: фактическое исполнение и явно выбранная наука. */
'use strict';
globalThis.ExecutionSummary = (() => {
  const finite=value=>typeof value==='number'&&Number.isFinite(value);
  const reasons={arrival_clock_or_recording_lineage_unavailable:'Не определены часы поступления или происхождение записи',
    sender_execution_unconfirmed:'Расчёт отправителя не подтверждён',observation_not_executed:'Наблюдение не выполнено',
    observation_execution_changed:'Исполнение наблюдения отличается от плана',recording_streams_unknown:'Не задан цифровой поток записи',
    not_fully_transmitted_in_forecast:'Передана не вся запись'};
  function transfers(value,executed) {
    const mapping=value.schedule?.scenario?.provenance?.system_program?.transfer_goals;
    const links=value.schedule?.scenario?.config?.system_transfers || {};
    const reports=value.twin?.final_state?.transfers || {};
    return Object.keys(mapping || reports).map(id=>{
      const report=reports[id],link=links[id] || {},goals=mapping?.[id];
      const executionConfirmed=!!(executed&&goals?.length&&goals.every(goal=>executed.has(goal)));
      const status=report?.status || (value.twin?.payload_refs?.final_state?'NOT_LOADED':'NOT_EVALUATED');
      const products=Array.isArray(report?.products)?report.products:[];
      const arrivals=products.map(row=>finite(row.received_at_s)?row.received_at_s:finite(row.known_arrival_bound_s)?row.known_arrival_bound_s:null);
      const arrival=products.length&&arrivals.every(finite)?Math.max(...arrivals):null;
      const deadline=report?.deadline_s ?? link.request?.deadline_s ?? null;
      const confirmed=executionConfirmed&&products.length>0&&products.every(row=>row.status==='DELIVERED')&&arrival!==null&&finite(deadline)&&arrival<=deadline;
      const labels={DELIVERED:confirmed?'Доставлено к сроку':'Исполнение не подтверждено',LATE:'Доставлено с опозданием',
        NOT_DELIVERED:'Запись доставлена не полностью',UNKNOWN:'Не удалось подтвердить доставку',NOT_EVALUATED:'Доставка не рассчитана',NOT_LOADED:'Сведения о доставке не загружены'};
      return {id,sender:link.transmitter_component_id || link.sender || null,station:link.receiver_component_id || link.station_id || null,
        receiver:report?.receiver_id || link.delivery_receiver_id || null,deadline,
        status,label:labels[status] || 'Неизвестное состояние доставки',confirmed:status==='DELIVERED'&&confirmed,
        arrival,upperBound:products.some(row=>row.time_is_upper_bound===true||finite(row.known_arrival_bound_s)),
        sent:finite(report?.sent_bytes)?report.sent_bytes:null,
        reasons:[...new Set([report?.reason,...products.map(row=>row.reason)].filter(Boolean).map(reason=>reasons[reason]||reason))]};
    });
  }
  function describe(value) {
    if (value?.type !== 'PlanEvaluation') return null;
    const program=value.schedule?.scenario?.provenance?.system_program;
    const executed=value.twin && !value.twin.payload_refs?.executed_actions
      ? new Set((value.twin.executed_actions||[]).map(action=>action.goal_id)) : null;
    const groups=program?.observation_goals;
    const requested=groups ? Object.keys(groups).length : null;
    const completed=groups && executed ? Object.values(groups).filter(goals=>goals.every(id=>executed.has(id))).length : null;
    const goals=value.schedule?.goals?.items, planned=new Set((value.schedule?.actions || []).map(action=>action.goal_id));
    const omitted=groups&&goals&&!value.schedule?.payload_refs?.actions
      ? Object.values(groups).filter(ids=>ids.length&&ids.every(id=>goals[id]?.optional===true&&!planned.has(id))).length : null;
    const profile=value.schedule?.scenario?.profile || {};
    const insufficient=value.science?.metrics?.data_identifiable===false;
    return {feasible:value.feasible, requested, completed,omitted,transfers:transfers(value,executed),epoch:value.schedule?.scenario?.epoch_utc,
      execution:value.twin ? (value.twin.success?'Исполнение подтверждено моделью':'Исполнение содержит нарушения или неполные данные') : 'Исполнение не рассчитано',
      science:value.science ? (insufficient?'Научная оценка получена; одних данных недостаточно для определения всех параметров':'Научная оценка получена')
        : (!profile.observation&&!profile.science ? 'Научный расчёт выключен' : 'Научная оценка не получена')};
  }
  function render(host,value) {
    const result=describe(value);host.replaceChildren();host.hidden=!result;if(!result)return;
    const node=(tag,text)=>{const el=document.createElement(tag);el.textContent=text;return el;};
    host.append(node('h2',result.feasible?'Программа допустима в выбранных моделях':'Программа требует проверки ограничений'));
    host.append(node('p',result.execution+'. '+result.science+'.'));
    if(result.requested!==null)host.append(node('p',result.completed===null
      ? 'Запрошено общих наблюдений: '+result.requested+'. Их исполнение не рассчитано.'
      : 'Подтверждено общих наблюдений: '+result.completed+' из '+result.requested+'.'));
    if(result.omitted>0)host.append(node('p','Не включено в план при разрешённом пропуске: '+result.omitted+'.'));
    if(result.transfers.length){
      host.append(node('h3','Доставка записей'));
      const unevaluated=result.transfers.every(row=>['NOT_EVALUATED','NOT_LOADED'].includes(row.status));
      host.append(node('p',unevaluated?'Запрошено заданий доставки: '+result.transfers.length+'. Подтверждения ещё не получены.':
        'Подтверждено заданий доставки: '+result.transfers.filter(row=>row.confirmed).length+' из '+result.transfers.length+'. Контакт сам по себе не подтверждает получение целой записи.'));
      const table=node('table'),caption=node('caption','Время в секундах от '+(result.epoch || 'начала опыта')+'. Объём — поток команды, включая копии; он не равен уникальному научному объёму.');
      table.className='delivery-summary-table';
      table.append(caption);const head=node('thead'),line=node('tr');
      const columns=['Задание / отправитель','Станция → получатель','Состояние','Срок, s','Готовность, s','Передано, byte'];
      for(const title of columns){const th=node('th',title);th.scope='col';line.append(th);}
      head.append(line);table.append(head);const body=node('tbody');
      const wrapper=node('div');wrapper.className='table-wrap';wrapper.append(table);host.append(wrapper);
      let page=0;const pageSize=30,controls=node('div');controls.className='button-row';
      const previous=node('button','Предыдущие'),next=node('button','Следующие'),counter=node('span');
      previous.type=next.type='button';controls.append(previous,counter,next);controls.hidden=result.transfers.length<=pageSize;host.append(controls);
      function draw(){body.replaceChildren();for(const row of result.transfers.slice(page*pageSize,(page+1)*pageSize)){
        const tr=node('tr');tr.dataset.transferId=row.id;
        tr.append(node('td',row.id+(row.sender?' / '+row.sender:'')),node('td',(row.station || 'Станция не указана')+' → '+(row.receiver || 'Получатель не определён')));
        const status=node('td',row.label);for(const reason of row.reasons)status.append(node('p',reason));tr.append(status);
        for(const value of [finite(row.deadline)?row.deadline:'Не задан',row.arrival===null?'Не определена':(row.upperBound?'Не позже ':'')+row.arrival,row.sent===null?'Не определён':row.sent])tr.append(node('td',String(value)));
        [...tr.children].forEach((cell,index)=>{cell.dataset.label=columns[index];});body.append(tr);
      }previous.disabled=page===0;next.disabled=(page+1)*pageSize>=result.transfers.length;counter.textContent='Страница '+(page+1)+' из '+Math.ceil(result.transfers.length/pageSize);}
      previous.addEventListener('click',()=>{page--;draw();});next.addEventListener('click',()=>{page++;draw();});table.append(body);draw();
    }
  }
  return {describe,render};
})();
