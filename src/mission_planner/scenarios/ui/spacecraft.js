/* Сценарий spacecraft: L1/L2 календарь и обзоры; L3 ресурсы КА, также используемые svlbi. */
export function install(host) {
const {$,state,node,button,bind,card,api,projectURL,formatMetric,canWrite,current,items,runOperation,selectObject,loadPlot,renderTelemetryField,updatePlotControls,operationInputAllowed,statuses,notify}=host;
function renderSpacecraftReport(o){
  const panel=$('spacecraft-report-export');panel.replaceChildren();
  panel.hidden=o?.type!=='PlanEvaluation'||o.schedule?.scenario?.scenario!=='spacecraft';
  if(panel.hidden)return;
  const select=node('select'),empty=node('option','Из выбранной оценки (если есть)');empty.value='';select.append(empty);
  for(const item of Object.values(state.project?.items||{})){
    if(item.type!=='EnsembleResult'||!o.schedule.checked_hash||item.schedule_hash!==o.schedule.checked_hash)continue;
    const option=node('option',item.name);option.value=item.name;select.append(option);
  }
  const label=node('label','Сохранённый ансамбль');label.append(select);panel.append(label);
  const link=node('a','Скачать результат КА (JSON)');link.download='spacecraft-report.json';
  const update=()=>{link.href=projectURL('/objects/'+encodeURIComponent(o.name)+'/tasks/spacecraft_report')+(select.value?'?ensemble_name='+encodeURIComponent(select.value):'');};
  select.addEventListener('change',update);update();panel.append(link);
  const help=node('a','Состав отчёта и источники показателей');help.href='/reference/manual/docs/scenarios/spacecraft/RESULTS.html';help.target='_blank';help.rel='noopener';panel.append(help);
}
let observationRequest=0,observationOffset=0;
const observationLabels={PENDING:'Ожидает проверки',FEASIBLE:'Допустимо',FEASIBLE_WITH_REPAIR:'Допустимо после repair',BLOCKED:'Невыполнимо',COMPLETED:'Выполнено',FAILED:'Не выполнено',SKIPPED:'Пропущено',LOCKED:'Зафиксировано'};
function observationSelection(o){return ['ExperimentIntent','ScheduleCandidate','TwinRunResult','PlanEvaluation'].includes(o?.type)&&(o.scenario||o.schedule?.scenario)?.scenario==='spacecraft';}
function resetObservations(o){
 observationRequest++;observationOffset=0;$('spacecraft-observations-tab').hidden=!observationSelection(o);
 $('spacecraft-observations-load').disabled=!observationSelection(o);
 $('spacecraft-observations-rows').replaceChildren();$('spacecraft-observations-page').textContent='';
 $('spacecraft-observations-message').textContent=observationSelection(o)?'Нажмите «Показать наблюдения», чтобы прочитать статусы сохранённой версии.':'';
 $('spacecraft-observations-prev').disabled=true;$('spacecraft-observations-next').disabled=true;
}
async function loadObservations(offset=0){
 const selected=current(),project=state.projectId,ticket=++observationRequest;
 if(!observationSelection(selected))return;
 for(const suffix of ['load','prev','next'])$('spacecraft-observations-'+suffix).disabled=true;
 $('spacecraft-observations-rows').replaceChildren();$('spacecraft-observations-page').textContent='';
 $('spacecraft-observations-message').textContent='Чтение сохранённых результатов…';
 const active=()=>ticket===observationRequest&&state.selected===selected&&state.projectId===project;
 try{
  const report=await api(projectURL('/objects/'+encodeURIComponent(selected.name)+'/tasks/spacecraft_observations?offset='+offset+'&limit=100'));
  if(!active())return;
  observationOffset=report.offset;
  $('spacecraft-observations-message').textContent='Эпоха: '+report.epoch_utc+(report.check_error?'. Расписание требует проверки: '+report.check_error:'.');
  $('spacecraft-observations-page').textContent=report.total?'Наблюдения '+(report.offset+1)+'–'+Math.min(report.offset+report.limit,report.total)+' из '+report.total:'Наблюдения отсутствуют';
  for(const record of report.observations){
   const evidence=record.checks,confirmation=[evidence.l2_checked?'L2 проверен':'L2 не подтверждён',evidence.l3_validated?'L3 подтверждён':'L3 не подтверждён',{intent:'Заявка',schedule:'Расписание',execution:'Исполнение',science:'Научная оценка'}[evidence.stage]];
   const row=node('tr'),cell=node('td'),details=node('details');details.append(node('summary','Показать контракт'),node('pre',JSON.stringify(record,null,2)));cell.append(details);
   row.append(node('td',record.id),node('td',record.obs_type.name),node('td',observationLabels[record.obs_type.status]||record.obs_type.status),node('td',confirmation.join(' · ')),node('td',[record.interval.moment_start,record.interval.moment_end].map(x=>x??'—').join(' / ')),cell);$('spacecraft-observations-rows').append(row);
  }
  $('spacecraft-observations-prev').disabled=report.offset===0;$('spacecraft-observations-next').disabled=report.offset+report.limit>=report.total;
 }catch(error){if(active())$('spacecraft-observations-message').textContent=error.message;}
 finally{if(active())$('spacecraft-observations-load').disabled=false;}
}
bind('spacecraft-observations-load',()=>loadObservations(0));
bind('spacecraft-observations-prev',()=>loadObservations(Math.max(0,observationOffset-100)));
bind('spacecraft-observations-next',()=>loadObservations(observationOffset+100));
function missionContext(){const o=state.selected;const allocation=o?.type==='MissionAllocation'?o:o?.allocation;const intent=allocation?.intent||(o?.type==='ExperimentIntent'&&o.scenario?.scenario==='spacecraft'?o:null);return {object:o,allocation,intent:intent?.scenario?.scenario==='spacecraft'?intent:null,progress:o?.type==='MissionProgress'?o:null};}

function renderMission(){
  const {object,allocation,intent,progress}=missionContext();$('mission-tab').hidden=!intent;
  if(state.missionWindowObject!==object?.name){state.missionWindowPage=0;state.missionWindowObject=object?.name;}$('mission-sky').hidden=true;$('mission-windows').replaceChildren();$('mission-fixed').replaceChildren();$('mission-sources').replaceChildren();
  $('mission-open-schedule').disabled=!progress?.schedule;$('mission-next').disabled=!canWrite()||!allocation||allocation.status!=='ALLOCATED'||progress?.status==='REFINED';
  if(!intent){$('mission-instruction').textContent='Выберите программу или результат её назначения.';$('mission-coverage').textContent='';return;}
  $('mission-instruction').textContent=progress?.status==='REFINED'?'Все заданные окна уточнены. Откройте проверенное расписание для следующего научного расчёта.':allocation?'Уточняйте окна последовательно. После отказа откройте последнюю попытку и исправьте входные данные.':'Задайте windows в параметрах действия «Распределить программу по окнам» на вкладке конфигурации.';
  const end=progress?.schedule?.scenario?.horizon_s||0;
  $('mission-coverage').textContent='Эпоха: '+intent.scenario.epoch_utc+'. Проверено L3 до '+end+' с из '+intent.scenario.horizon_s+' с.'+(end<intent.scenario.horizon_s?' Оставшийся горизонт требует уточнения.':'');
  const done=new Set(progress?.processed_window_ids||[]);
  const windows=allocation?.windows||[],page=state.missionWindowPage||0,begin=page*14;$('mission-calendar-prev').disabled=page===0;$('mission-calendar-next').disabled=begin+14>=windows.length;$('mission-calendar-page').textContent=windows.length?'Окна '+(begin+1)+'–'+Math.min(begin+14,windows.length)+' из '+windows.length:'Окна не заданы';for(const w of windows.slice(begin,begin+14)){const attempts=(progress?.history||[]).filter(x=>x.window_id===w.window_id);const last=attempts.at(-1);const row=node('tr');row.append(node('td',w.mission_year+' / '+w.campaign_id),node('td',w.start_utc||w.start_s+' с'),node('td',w.end_utc||w.end_s+' с'),node('td',String(allocation.assignments[w.window_id]?.length||0)),node('td',String(w.quantum_s)),node('td',done.has(w.window_id)?'Проверено L3':last?'Требуется исправление':'Ожидает уточнения'));$('mission-windows').append(row);}
  for(const session of intent.scenario.config.fixed_svlbi_sessions||[]){
    const matches=b=>b.node.provenance?.fixed_session_id===session.session_id;
    const checked=progress?.schedule?.status==='FEASIBLE'&&progress.schedule.diagnostics?.check_level==='dynamics'&&(progress.schedule.blocks||[]).some(b=>matches(b)&&b.configuration_revalidation?.node_hash);
    const imported=(intent.blocks||[]).some(matches);
    const instruction=checked?'Блок проверен в составе программы':imported?'Сеанс добавлен; уточните окно миссии для проверки L3':'Добавьте проверенный сеанс действием «Добавить фиксированный КРСДБ-сеанс»';
    $('mission-fixed').append(node('p',session.session_id+' · '+session.start_s+'–'+session.end_s+' с · '+instruction));
  }
  if(!(intent.scenario.config.fixed_svlbi_sessions||[]).length)$('mission-fixed').append(node('p','Внешние сеансы не заданы.','muted'));
  if(progress?.last_attempt?.status!=='FEASIBLE'&&progress?.last_attempt){const name=progress.last_attempt.name;$('mission-fixed').append(button('Открыть последнюю попытку',()=>selectObject(name)));}
  renderMissionSources();if($('mission-sky-details').open)loadPlot('mission-sky','sky',object.name).catch(e=>notify(e.message,true));
}

function renderMissionSources(){
  const {allocation,intent,progress}=missionContext();const box=$('mission-sources');box.replaceChildren();if(!intent)return;
  const query=$('mission-source-search').value.toLowerCase();const sources=intent.scenario.config.sources||[];const filtered=sources.filter(s=>s.source_id.toLowerCase().includes(query));
  const goals=Object.values(intent.goals.items||{}), placed=new Set((progress?.schedule?.actions||[]).map(a=>a.goal_id));const assigned=new Set(Object.values(allocation?.assignments||{}).flat());
  const processed=new Set((progress?.history||[]).filter(x=>x.status==='FEASIBLE').flatMap(x=>x.assigned_goal_ids));
  $('mission-source-count').textContent=filtered.length>100?'Показано 100 из '+filtered.length+'. Уточните ID источника для поиска.':'Источников: '+filtered.length;
  for(const source of filtered.slice(0,100)){const related=goals.filter(g=>g.target_id===source.source_id);const checked=related.filter(g=>placed.has(g.name)).length;let status='Нет заданной цели';if(related.length)status=checked?'Проверено L3: '+checked+' из '+related.length:related.every(g=>processed.has(g.name))?'Пропущено при уточнении':related.some(g=>assigned.has(g.name))?'Назначено; ожидает L3':allocation?'Не назначено':'Ожидает назначения';const row=node('tr');row.append(node('td',source.source_id),node('td',[source.ra_rad,source.dec_rad].map(x=>Number.isFinite(x)?x.toFixed(5):'—').join(' / ')),node('td',({point:'Точка',scan_bkna:'Скан БКНА',scan_spacecraft:'Скан КА',spectral_survey:'Спектральный обзор',calibration:'Калибровка'})[source.mode||related[0]?.kind]||source.mode||related[0]?.kind||'—'),node('td',source.priority??related[0]?.priority??'—'),node('td',status));box.append(row);}
}

function renderSpacecraftResources(){
  const box=$('spacecraft-resource-cards'),data=state.telemetry;
  box.replaceChildren();box.hidden=!['spacecraft','svlbi'].includes(data?.scenario);if(box.hidden)return;
  const candidates=data.fields.filter(f=>/^wheel_[1-9][0-9]*_margin_nms$/.test(f.field));
  let wheel=null,minimum=Infinity;
  for(const f of candidates)for(const g of f.groups)if(g.minimum<minimum){minimum=g.minimum;wheel=f;}
  const definitions=[['Память: мин. свободно','memory_free_bytes'],['Маховики: мин. запас',wheel?.field],['АКБ: мин. заряд','battery_charge_ah'],['Температура модели','temperature_k']];
  for(const [title,key] of definitions){
    const field=data.fields.find(f=>f.field===key),groups=field?.groups||[];
    const missing=!groups.length||field?.model_status.includes('not_modeled');
    const low=groups.length?Math.min(...groups.map(g=>g.minimum)):null,high=groups.length?Math.max(...groups.map(g=>g.maximum)):null;
    const value=missing?'Нет отсчётов':key==='temperature_k'?formatMetric(low)+' — '+formatMetric(high):formatMetric(low);
    const item=button('',()=>{$('plot-field').value=key;renderTelemetryField();return loadPlot('science-plot','resources',current().name);},'card');
    item.disabled=missing;item.append(node('small',title+(field?.unit?' · '+field.unit:'')),node('strong',String(value)));
    if(field===wheel)item.append(node('p',field.label));
    if(field?.model_status.includes('not_modeled'))item.lastChild.textContent='Модель не задана';
    box.append(item);
  }
}

function renderCalibration(schedule,object){
  const goals=Object.values(schedule.goals.items).filter(g=>g.parameters.flag_is_calibration_needed);
  $('calibration-details').hidden=schedule.scenario.scenario!=='spacecraft'||!goals.length;
  $('calibration-rows').replaceChildren();$('calibration-exclusions').replaceChildren();
  if($('calibration-details').hidden)return;
  const twin=object.type==='TwinRunResult'?object:object.twin;
  for(const goal of goals){
    const science=schedule.actions.find(a=>a.goal_id===goal.name),cal=schedule.actions.find(a=>a.goal_id===goal.parameters.calibration_goal_id);
    const gap=science&&cal?(goal.parameters.calibration_request.position==='before'?science.start_s-cal.start_s-cal.duration_s:cal.start_s-science.start_s-science.duration_s):null;
    let status=!science?(goal.optional?'Цель пропущена':'Цель не размещена'):!cal?'Нет калибровки':schedule.status==='FEASIBLE'&&schedule.diagnostics.check_level==='dynamics'?'Проверено L3':'Требуется проверка';
    if(science&&cal&&twin)status=twin.executed_actions.some(a=>a.goal_id===cal.goal_id)?'Калибровка исполнена':'Исполнение не подтверждено';
    const row=node('tr');row.append(node('td',goal.name),node('td',cal?.target_id||'—'),node('td',cal?String(cal.start_s):'—'),node('td',gap===null?'—':String(formatMetric(gap))),node('td',status));$('calibration-rows').append(row);
  }
  const receipt=schedule.diagnostics.calibration_selection;
  $('calibration-search-status').textContent=receipt?'Рассмотрено назначений: '+receipt.attempts.length+' из '+receipt.combinations+'. Сравнение: приоритет пропущенных целей, затем время разворотов.':'';
  const reasons={angular_separation:'слишком далеко от цели',role_or_disabled:'неподходящая роль или источник отключён',measurement_time_or_band:'нет актуальных измерений во всех диапазонах',observation_contract_missing:'не задан контракт наблюдения',instrument_band_coverage:'прибор не покрывает диапазоны',different_requested_source:'закреплён другой источник',measurement_age:'устаревшее измерение',missing_band:'нет измерения диапазона',missing_evidence:'нет источника измерения',flux:'недостаточный поток',compactness:'недостаточная компактность',variability:'превышен предел изменчивости',visibility:'источник недоступен'};
  for(const [goal,entries] of Object.entries(receipt?.excluded||{}))for(const entry of entries.slice(0,20)){
    const description=entry.reasons.map(r=>{const [code,band]=r.split(':');return (reasons[code]||code)+(band?' ('+band+')':'');}).join(', ');
    $('calibration-exclusions').append(node('p',goal+' · '+entry.source_id+': '+description,'muted small'));
  }
}

function renderSurveySearch(schedule){
  const receipt=schedule.diagnostics?.survey_search;
  $('survey-search-details').hidden=!receipt;
  $('survey-search-rows').replaceChildren();
  if(!receipt)return;
  $('survey-search-summary').textContent='Выбранный вариант: '+receipt.selected_slew_duration_s+' с разворотов. Глобальный минимум не доказан.';
  for(const [index,trial] of receipt.trials.entries()){
    const row=node('tr');
    row.append(node('td',index+1),node('td',trial.seed),node('td',trial.slew_duration_s??'—'),node('td',statuses[trial.status]||trial.status));
    $('survey-search-rows').append(row);
  }
}

function renderDumpRecovery(schedule,object){
  const box=$('dump-recovery-details'),rows=$('dump-recovery-rows');rows.replaceChildren();
  const dumps=['spacecraft','svlbi'].includes(schedule.scenario.scenario)?schedule.actions.filter(a=>a.kind==='momentum_dump'):[];
  const search=['spacecraft','svlbi'].includes(schedule.scenario.scenario)?schedule.diagnostics?.momentum_search:null;
  box.hidden=!dumps.length&&!search;rows.closest('.table-wrap').hidden=!dumps.length;
  $('dump-search-summary').textContent='';$('dump-recovery-instruction').textContent='';
  if(search){
    const reasons={wheel_saturation:'Поиск разгрузки вызван превышением момента маховиков.',outer_request:'Запрошена ранняя разгрузка.',not_needed:'Динамическая проверка пройдена без новой разгрузки.',no_wheel_saturation_evidence:'Нарушения не подтверждают необходимость разгрузки; проверьте список ошибок.'};
    $('dump-search-summary').textContent=(reasons[search.trigger]||'')+' Рассмотрено вариантов: '+search.attempts.length+'.'+
      (search.budget_exhausted?' Исчерпан бюджет поиска. Увеличьте его или измените сетку разгрузок.':search.grid_exhausted?' Подтверждённый вариант не найден. Измените допустимые старты или длительности разгрузки.':'');
  }
  if(!dumps.length)return;
  const twin=object.type==='TwinRunResult'?object:object.twin;
  const measured=twin?(twin.final_state?.momentum_dumps||[]):(schedule.diagnostics.momentum_dumps||[]);
  for(const dump of dumps){
    const stabilization=schedule.actions.find(a=>a.goal_id===dump.parameters.stabilization_goal_id);
    const value=measured.find(m=>m.dump_goal_id===dump.goal_id);
    const method=dump.parameters.delta_v_measure==='net'?'Модуль вектора':'Сумма модулей';
    const status=!stabilization?'Нет стабилизации':!value?'Требуется моделирование':value.complete?'Восстановление подтверждено':'Восстановление не подтверждено';
    const row=node('tr');row.append(node('td',dump.name),node('td',method),
      node('td',value?.delta_v_for_policy_mm_s===undefined?'—':String(formatMetric(value.delta_v_for_policy_mm_s))),
      node('td',value?.required_stabilization_s===undefined?'—':String(formatMetric(value.required_stabilization_s))),
      node('td',stabilization?String(stabilization.duration_s):'—'),node('td',status));rows.append(row);
  }
  $('dump-recovery-instruction').textContent=measured.some(m=>m.required_stabilization_s>(schedule.actions.find(a=>a.goal_id===m.stabilization_goal_id)?.duration_s||0))?
    'Нажмите «Исправить расписание»: в поиск будет передано время стабилизации по измеренному импульсу. После исправления повторите моделирование.':
    'После изменения разгрузки повторите моделирование: импульс и требуемое время стабилизации пересчитываются из начального состояния.';
}

function renderSpacecraftEvent(schedule){const box=$('spacecraft-event-summary');box.replaceChildren();const r=schedule.diagnostics?.mission_event;if(!r)return;const outcomes={scheduled:'Внеплановая цель включена в проверенный план',skipped:'Внеплановая цель пропущена',unconfirmed:'Исполнение внеплановой цели не подтверждено'};box.append(node('p',(outcomes[r.outcome]||'Событие ожидает пересчёта')+' · '+r.at_utc));box.append(node('p','Окно пересчёта: '+r.window_s.join(' — ')+' с. Прошедшие и начавшиеся действия сохранены.'));if(r.optimization_ref)box.append(button('Открыть варианты Парето',()=>selectObject(r.optimization_ref)));}
bind('mission-next',()=>runOperation('refine_mission',current().name,{}));
bind('mission-source-search',renderMissionSources,'input');
bind('mission-calendar-prev',()=>{state.missionWindowPage=Math.max(0,(state.missionWindowPage||0)-1);renderMission();});
bind('mission-calendar-next',()=>{state.missionWindowPage=(state.missionWindowPage||0)+1;renderMission();});
bind('mission-sky-details',()=>{if($('mission-sky-details').open)return loadPlot('mission-sky','sky',current().name);},'toggle');
bind('mission-open-schedule',()=>{const schedule=missionContext().progress?.schedule;if(schedule)selectObject(schedule.name);});

const operations={generate_science_catalogue:'Создать синтетический каталог Single Dish',create_catalogue_intent:'Создать задачу из каталога',import_fixed_session:'Добавить фиксированный КРСДБ-сеанс',plan_survey:'Построить спектральный обзор',save_survey_block:'Сохранить обзор блоком',allocate_mission:'Распределить программу по окнам',refine_mission:'Уточнить следующее окно',add_target_of_opportunity:'Добавить внеплановую цель'};
function operationAllowed(key,o){
 if(key==='create_catalogue_intent')return o?.type==='DataProduct'&&o.format_id==='spacecraft-synthetic-catalogue-1.0';
 if(key==='generate_science_catalogue')return o?.type==='ExperimentIntent'&&o?.scenario?.scenario==='spacecraft';
 if(key==='import_fixed_session')return o?.scenario?.scenario==='spacecraft'&&!!o.scenario.config.fixed_svlbi_sessions?.length;
 if(['plan_survey','save_survey_block'].includes(key)){if(o?.scenario?.scenario!=='spacecraft')return false;if(key==='plan_survey'&&o.type==='ScheduleCandidate')return true;return Object.values(o.goals?.items||{}).some(g=>g.kind==='spectral_survey');}
 if(key==='allocate_mission'||key==='add_target_of_opportunity')return o?.scenario?.scenario==='spacecraft';
 if(key==='refine_mission')return o?.type==='MissionAllocation'?o.status==='ALLOCATED':o?.status!=='REFINED';
}
return {operations,operationAllowed,
 metricLabel(o,key){
  if(key.startsWith('completion_by_survey:'))return 'Полнота обзора '+key.slice('completion_by_survey:'.length);
  const wheel=key.match(/^minimum_wheel_(\d+)_margin_nms$/);
  if(wheel)return 'Минимальный запас маховика '+wheel[1];
 },
 metricLabels:{total_slew_time_s:'Время перенаведений',dump_count:'Число разгрузок',fuel_used_kg:'Расход топлива',idle_time_s:'Время без рабочих команд',calibration_time_s:'Время калибровок и их служебных команд',calibration_transition_time_s:'Время наведения на калибровки',calibration_overhead_s:'Калибровки с наведением',generated_bytes:'Сформировано данных',recorded_bytes:'Направлено на запись',downlinked_bytes:'Передано уникальных данных',downlinked_generated_fraction:'Отношение переданных данных к сформированным',terminal_memory_bytes:'Занятая память в конце',minimum_battery_charge_ah:'Минимальный заряд АКБ',maximum_wheel_momentum_fraction:'Максимальная доля предела маховика',minimum_normalized_resource_margin:'Минимальный нормированный запас',minimum_battery_reserve_margin_ah:'Минимальный запас АКБ над резервом',minimum_memory_free_bytes:'Минимальная свободная память',minimum_propellant_reserve_margin_kg:'Минимальный запас топлива над резервом',missed_mandatory_goals:'Неполностью выполнено обязательных целей','completion_by_class:point':'Выполнение точечных наблюдений','completion_by_class:scan_bkna':'Выполнение сканирований БКНА','completion_by_class:scan_spacecraft':'Выполнение сканирований корпусом','completion_by_class:spectral_survey':'Выполнение точек спектральных обзоров',science_completion:'Выполнение программы с учётом приоритета',scientific_value:'Полученная научная ценность',requested_scientific_value:'Запрошенная научная ценность',completed_priority:'Выполненный приоритет',requested_priority:'Запрошенный приоритет',completed_urgency:'Выполненная срочность',requested_urgency:'Запрошенная срочность',mandatory_completion_fraction:'Выполнение обязательных целей',too_completion_fraction:'Выполнение внеплановых целей',too_skipped_count:'Пропущено внеплановых целей',completed_goals:'Полностью выполнено целей',requested_goals:'Запрошено целей'},
 operationDisabled(key,o){return ['add_target_of_opportunity','save_survey_block'].includes(key)&&(o?.status!=='FEASIBLE'||key==='save_survey_block'&&o?.diagnostics?.check_level!=='dynamics');},
 overviewHint(o){if(o?.type==='ExperimentIntent'&&Object.values(o.goals?.items||{}).some(g=>g.kind==='spectral_survey'))return 'Проверьте точки и экспозиции на вкладке «Конфигурация», затем нажмите «Построить спектральный обзор».';},
 defaultTab(o){if(['MissionAllocation','MissionProgress'].includes(o?.type)&&missionContext().intent)return 'mission';},
 renderSelection(o){renderMission();resetObservations(o);},
 renderOperations(o){$('spacecraft-catalogue-help').hidden=!operationAllowed('generate_science_catalogue',o);const catalogue=o?.type==='DataProduct'&&o.format_id==='spacecraft-synthetic-catalogue-1.0';$('spacecraft-catalogue-export').hidden=!catalogue;if(catalogue)$('spacecraft-catalogue-download').href=projectURL('/objects/'+encodeURIComponent(o.name)+'/tasks/export_science_catalogue');$('fixed-session-help').hidden=!(o?.type==='ExperimentIntent'&&operationAllowed('import_fixed_session',o));$('survey-help').hidden=o?.scenario?.scenario!=='spacecraft';$('target-event-help').hidden=o?.type!=='ScheduleCandidate'||o?.scenario?.scenario!=='spacecraft';},
 renderPlan(schedule,o){$('spacecraft-event-summary').replaceChildren();for(const id of ['calibration-details','dump-recovery-details','survey-search-details'])$(id).hidden=true;if(schedule){renderSpacecraftEvent(schedule);renderCalibration(schedule,o);renderDumpRecovery(schedule,o);renderSurveySearch(schedule);}},
 renderScience(o){$('spacecraft-resource-cards').hidden=true;renderSpacecraftReport(o);},
 telemetryLoaded:renderSpacecraftResources
};
}
