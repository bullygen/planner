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
      return {id,sender:link.transmitter_component_id || link.sender || null,station:link.receiver_component_id || link.receiver || null,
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
    const workflow=value.provenance?.system_workflow;
    const placeholder=value.science?.fidelity==='workflow_placeholder' || value.science?.provenance?.workflow_placeholder===true;
    return {feasible:value.feasible, requested, completed,omitted,workflow,transfers:transfers(value,executed),epoch:value.schedule?.scenario?.epoch_utc,
      execution:value.twin ? (value.twin.success?'Исполнение подтверждено моделью':'Исполнение содержит нарушения или неполные данные') : 'Исполнение не рассчитано',
      science:placeholder ? 'Научный этап выполнен как заглушка; научные показатели не вычислены'
        : value.science ? (['NOT_AVAILABLE','UNKNOWN','INVALID'].includes(value.science.inference?.status)
          ?'Научный этап завершён без подтверждённой оценки':insufficient?'Научная оценка получена; одних данных недостаточно для определения всех параметров':'Научная оценка получена')
        : workflow?.status==='COMPLETE' ? 'Результаты дополнительной обработки сохранены отдельно'
        : (!profile.observation&&!profile.science ? 'Научный расчёт выключен' : 'Научная оценка не получена')};
  }
  function render(host,value,{select,available=()=>true}={}) {
    const result=describe(value);host.replaceChildren();host.hidden=!result;if(!result)return;
    const node=(tag,text)=>{const el=document.createElement(tag);el.textContent=text;return el;};
    host.append(node('h2',result.feasible?'Программа допустима в выбранных моделях':'Программа требует проверки ограничений'));
    host.append(node('p',result.execution+'. '+result.science+'.'));
    if(result.requested!==null)host.append(node('p',result.completed===null
      ? 'Запрошено общих наблюдений: '+result.requested+'. Их исполнение не рассчитано.'
      : 'Подтверждено общих наблюдений: '+result.completed+' из '+result.requested+'.'));
    if(result.omitted>0)host.append(node('p','Не включено в план при разрешённом пропуске: '+result.omitted+'.'));
    if(result.workflow){
      const section=node('section','');section.append(node('h3','Обработка результата'));
      section.append(node('p',result.workflow.status==='COMPLETE'?'Последовательность выполнена':'Обработка не запущена: нет результата исполнения'));
      const outputs=Object.entries(result.workflow.outputs || {});
      if(outputs.some(([,entry])=>entry.placeholder))section.append(node('p','Среди результатов есть номинальный научный этап; он не подтверждает физические оценки.'));
      const actions=node('div','');actions.className='button-row';
      for(const [step,entry] of outputs){
        const open=node('button','Открыть: '+(entry.title || step));open.type='button';open.disabled=!select || !available(entry.name);
        open.addEventListener('click',()=>{if(select && available(entry.name))select(entry.name);});actions.append(open);
      }
      section.append(actions);host.append(section);
    }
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
  function stateConditions(value) {
    const twin=value?.type==='TwinRunResult'?value:value?.twin;
    const schedule=value?.type==='ScheduleCandidate'?value:value?.schedule || twin?.schedule;
    const assessments=twin?.provenance?.condition_assessment ? {'':twin.provenance.condition_assessment}
      : twin?.provenance?.condition_assessments || {};
    const records=Object.entries(assessments).flatMap(([model,report])=>(report.requests || []).map(request=>({
      request,model,check:(report.checks || []).find(row=>row.action_id===request.action_id&&row.phase===request.phase&&row.rule===request.rule.name)})));
    const declarations=schedule?.scenario?.provenance?.system_program?.state_conditions;
    const requests=declarations?.length?declarations:records.map(record=>({...record.request.description,
      name:record.request.description?.name || record.request.rule.name,
      rule:record.request.rule.name,phase:record.request.phase,program_goal_id:record.request.description?.program_goal_id || record.request.goal_id}));
    const planned=new Set((schedule?.actions || []).map(action=>action.goal_id));
    return requests.map(item=>{
      const record=records.find(row=>row.request.rule.name===item.rule&&row.request.phase===item.phase&&
        (row.request.description?.program_goal_id || row.request.goal_id)===item.program_goal_id);
      const check=record?.check, omission=schedule?.status==='FEASIBLE'&&!planned.has(item.program_goal_id)&&
        schedule?.goals?.items?.[item.program_goal_id]?.optional===true;
      const sampled=Number.isInteger(check?.samples)&&check.samples>0&&finite(check.first_s)&&finite(check.last_s)
        &&typeof check.violated==='boolean'&&check.ranges&&typeof check.ranges==='object'&&check.units
        &&Object.entries(check.ranges).every(([key,range])=>Array.isArray(range)&&range.length===2&&range.every(finite)
          &&range[0]<=range[1]&&typeof check.units[key]==='string');
      const status=!sampled?(omission?'Задание пропущено':check?.not_retained_reason==='extends_after_termination'
        ?'Нет сводки до общей отсечки':'Нет сохранённой проверки'):check.violated===true
        ?(item.phase==='abort'?'Прогноз прерван':'Предусловие не выполнено')
        :(item.phase==='abort'?'На отсчётах не сработало':'Предусловие выполнено');
      return {...item,model:record?.model,status,samples:sampled?check.samples:null,
        first:sampled&&finite(check.first_s)?check.first_s:null,last:sampled&&finite(check.last_s)?check.last_s:null,
        ranges:sampled?check.ranges || {}:{},units:sampled?check.units || {}:{}};
    });
  }
  function renderConditions(host,value) {
    const rows=stateConditions(value);host.replaceChildren();host.hidden=!rows.length;if(host.hidden)return;
    const node=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;};
    const number=(value,digits=6)=>finite(value)?new Intl.NumberFormat('ru-RU',{maximumSignificantDigits:digits}).format(value):'Нет оценки';
    host.append(node('h3','Условия состояния моделей'));
    host.append(node('p','Условия проверены на отсчётах модели. Диапазон — минимум и максимум проверенных значений; непрерывное соблюдение между отсчётами не подтверждается. Прерывание прогноза не означает команду аппаратуре.'));
    const table=node('table'),head=node('thead'),titles=node('tr'),body=node('tbody');table.className='state-condition-table';
    const columns=['Условие / объект','Задание / момент проверки','Результат','Отсчёты / время, s','Проверенные значения'];
    for(const title of columns)titles.append(node('th',title));head.append(titles);table.append(head,body);
    let page=0;const size=25,controls=node('div');controls.className='button-row';
    const previous=node('button','Предыдущие'),next=node('button','Следующие'),counter=node('span');
    previous.type=next.type='button';controls.append(previous,counter,next);controls.hidden=rows.length<=size;
    function draw(){body.replaceChildren();for(const row of rows.slice(page*size,(page+1)*size)){
      const tr=node('tr');tr.dataset.conditionName=row.name;
      const samples=row.samples===null?'Нет отсчётов':row.samples+' / '+number(row.first)+(row.last!==row.first?' … '+number(row.last):'');
      const condition=node('td',row.name+' / '+(row.component_title || row.component_id || row.model || 'Модель'));
      if(row.expression?.kind==='threshold')condition.append(node('p',(row.fields?.value?.title || row.expression.field)+' '+row.expression.operator+' '+number(row.expression.value)+' '+row.expression.unit));
      else if(row.expression?.source)condition.append(node('p',row.expression.source));
      tr.append(condition,
        node('td',row.program_goal_id+' / '+(row.phase==='abort'?'В ходе действия':'На входе')),
        node('td',row.status),node('td',samples));
      const values=node('td');for(const [key,range] of Object.entries(row.ranges)){
        const title=row.fields?.[key]?.title || key;
        let text='Нет оценки';
        if(Array.isArray(range)&&range.length===2&&range.every(finite)){
          let digits=6;while(digits<15&&range[0]!==range[1]&&number(range[0],digits)===number(range[1],digits))digits++;
          text=number(range[0],digits)+(range[1]!==range[0]?' … '+number(range[1],digits):'');
        }
        const shown=node('p',title+': '+text+(row.units[key]?' '+row.units[key]:''));shown.title=JSON.stringify(range)+' '+(row.units[key] || '');values.append(shown);
      }if(!values.children.length)values.textContent='Нет оценки';tr.append(values);
      [...tr.children].forEach((cell,index)=>cell.dataset.label=columns[index]);body.append(tr);
    }previous.disabled=page===0;next.disabled=(page+1)*size>=rows.length;counter.textContent='Страница '+(page+1)+' из '+Math.ceil(rows.length/size);}
    previous.addEventListener('click',()=>{page--;draw();});next.addEventListener('click',()=>{page++;draw();});
    const wrapper=node('div');wrapper.className='table-wrap';wrapper.append(table);host.append(wrapper,controls);draw();
  }
  return {describe,render,stateConditions,renderConditions};
})();
