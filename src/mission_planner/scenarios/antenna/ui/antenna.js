/* Сценарий antennaarray: L2 события сети, L3 движение, L4 ПВЗ и отчёт. */
export function install(host) {
const {$,state,node,button,bind,card,api,projectURL,formatMetric,canWrite,current,items,runOperation,selectObject,loadPlot,renderTelemetryField,updatePlotControls,operationInputAllowed,statuses,notify}=host;
const scienceMetricLabels={scans_total:'Запланировано сканов',physically_completed_scans:'Физически завершено сканов',failed_scans:'Сканов без пригодных задержек',observations:'Базовые задержки',identifiable:'Параметры идентифицируемы',sigma_xp_rad:'σ полюса xp',sigma_yp_rad:'σ полюса yp',sigma_ut1_s:'σ UT1',fisher_logdet_scaled:'log det нормированной информации ПВЗ',fisher_condition_number:'Число обусловленности ПВЗ',successful_scans:'Выполнено сетевых сканов',successful_baseline_delays:'Получено базовых задержек',successful_scans_per_day:'Темп сетевых сканов',successful_baseline_delays_per_day:'Темп базовых задержек',median_source_switch_interval_s:'Медиана смены источника',p90_source_switch_interval_s:'90-й процентиль смены источника',science_duty_cycle:'Доля времени наблюдений',idle_fraction:'Доля простоя сети',mean_slew_time_s:'Среднее время перенаведения сети',time_to_eop_information_threshold_s:'Достижение точности ПВЗ от эпохи'};
Object.assign(scienceMetricLabels, {
  structural_redundancy:'Минимальный резерв станций исходной сети',
  observations_target_fraction:'Доля целевого темпа наблюдений',
  mean_stations_per_scan:'Среднее число станций в скане', minimum_stations_in_successful_scan:'Минимум станций в успешном скане',
  mean_scan_duration_s:'Средняя длительность скана', station_scan_count_std:'Разброс числа сканов между станциями',
  station_participation_entropy:'Энтропия участия станций (ln)', mean_source_quality_weight:'Средний заданный вес источника',
  celestial_direction_entropy:'Энтропия направлений ICRF (ln)', celestial_occupied_pixel_fraction:'Доля посещённых ячеек ICRF',
  mean_station_occupied_pixel_fraction:'Средняя доля ячеек az/el станций', min_station_occupied_pixel_fraction:'Минимальная доля ячеек az/el станций',
  min_window_celestial_occupied_fraction:'Минимальное покрытие ICRF по интервалам',
  min_window_station_occupied_fraction:'Минимальное покрытие станций по интервалам'
});

// Только antennaarray: конечный набор альтернативных событий с repair.
Object.assign(scienceMetricLabels, {
  confirmed_repair_probability:'Вероятность подтверждённого восстановления',
  confirmed_repair_cases:'Подтверждённых восстановлений', case_count:'Проверено случаев',
  mean_science_retention:'Среднее отношение информации ПВЗ', p05_science_retention:'5-й процентиль отношения информации ПВЗ',
  worst_case_science_retention:'Наименьшее отношение информации ПВЗ',
  science_retention_known_probability_mass:'Вероятностная масса с известным отношением информации',
  quality_pass_probability_confirmed:'Подтверждённая вероятность достижения научных порогов',
  quality_unknown_probability_mass:'Вероятностная масса с неизвестным достижением порогов',
  total_replanning_wall_s:'Суммарное время вычисления восстановления', mean_replanning_wall_s:'Среднее время вычисления восстановления'
});
function renderAntennaRecovery(o) {
  const panel=$('antenna-recovery');panel.replaceChildren();panel.hidden=o.summary?.schema!=='antenna-recovery-1.0';
  if(panel.hidden)return;
  panel.append(node('h2','Восстановление по событиям'));
  if(o.payload_refs?.samples && !o.samples?.length) {
    panel.append(node('p','Случаи сохранены в отдельном артефакте.'),button('Загрузить таблицу случаев',loadAntennaRecovery));return;
  }
  const table=node('table'),head=node('tr'),body=node('tbody'),wrapper=node('div',undefined,'table-wrap');
  for(const label of ['Случай','Вероятность','Восстановление','Отношение информации ПВЗ','Научные пороги','Изменено целей','До первого полезного скана, с','Вычисление repair, с','Диагностика'])head.append(node('th',label));
  const header=node('thead');header.append(head);table.append(header,body);wrapper.append(table);panel.append(wrapper);
  for(const sample of o.samples||[]) {
    const row=node('tr');
    const quality=sample.quality_pass===true?'Выполнены':sample.quality_pass===false?'Не выполнены':o.summary.quality_status==='not_requested'?'Не заданы':'Не определено';
    for(const value of [sample.case,sample.weight,sample.repair_success?'Подтверждено':'Не подтверждено',sample.science_retention,quality,sample.changed_goal_count,sample.time_to_first_science_s,sample.replanning_wall_s,sample.error?.message||(sample.violations||[]).join(', ')||'—'])row.append(node('td',value===null||value===undefined?'Не определено':formatMetric(value)));
    body.append(row);
  }
}

async function loadAntennaRecovery() {
  const projectId=state.projectId,name=state.selected?.name;
  const data=await api(projectURL('/objects/'+encodeURIComponent(name)+'?materialize=true'));
  if(projectId!==state.projectId||name!==state.selected?.name)return;
  renderAntennaRecovery(data);renderAntennaNetwork(data);
}

function renderAntennaNetwork(o) {
  const box=$('antenna-network');box.replaceChildren();box.hidden=true;
  const summary=o.robustness||o.summary||o, report=summary.network_availability;
  if(report?.schema!=='antenna-network-availability-1.0')return;
  box.hidden=false;
  box.append(node('h3','Доступность станций'),node('p',`Исходная сеть: минимум ${report.minimum_available_stations} доступных станций; для скана требуется ${report.minimum_stations_per_science_scan}. Минимальный резерв: ${report.structural_redundancy}.`));
  const message=report.structural_redundancy<0?'На части интервала станций недостаточно даже без дополнительного отказа.':report.structural_redundancy===0?'Резерва нет: потеря одной станции нарушает минимальный состав скана.':'Числа станций достаточно для потери одной станции на всём интервале.';
  box.append(node('p',message),node('p','Это ограничение по числу подключённых станций. Видимость, движение антенн, качество ПВЗ и результат восстановления проверяются отдельно.'));
  if(report.legacy_two_station_mode)box.append(node('p','Включён двухстанционный режим; применён минимум 2 станции.'));
  const makeTable=(headers,rows)=>{const wrap=node('div',undefined,'table-wrap'),table=node('table'),head=node('thead'),title=node('tr'),body=node('tbody');for(const text of headers)title.append(node('th',text));head.append(title);for(const values of rows){const row=node('tr');for(const value of values)row.append(node('td',value===null||value===undefined?'Не определено':String(value)));body.append(row);}table.append(head,body);wrap.append(table);box.append(wrap);};
  const intervals=report.intervals||[];
  if(intervals.length)makeTable(['Начало, с','Конец, с','Доступно станций','Резерв'],intervals.slice(0,200).map(r=>[r.start_s,r.end_s,r.n_available,r.structural_redundancy]));
  if(intervals.length>200)box.append(node('p','Показаны первые 200 интервалов. Полный список доступен в числовом результате.'));
  if(summary.strata?.length)makeTable(['Сценарий отказа','Диапазон минимального резерва по реализациям','Реализаций без расчёта доступности'],summary.strata.map(r=>[r.name,r.sample_minimum_redundancy_range?.join(' … '),r.unknown_samples]));
  if(summary.schema==='antenna-recovery-1.0' && o.samples?.length)makeTable(['Событие','Минимальный резерв после события'],o.samples.map(r=>[r.case,r.network_availability?.structural_redundancy]));
}

function renderAntennaReport(o) {
  const panel=$('antenna-report-export');panel.replaceChildren();
  panel.hidden=o.type!=='PlanEvaluation'||o.schedule?.scenario?.scenario!=='antennaarray';
  if(panel.hidden)return;
  const fields={};
  for(const [key,label,test] of [
    ['ensemble_name','Monte Carlo',x=>x.type==='EnsembleResult'&&x.summary?.estimator==='stratified_monte_carlo'],
    ['recovery_name','Восстановление по событиям',x=>x.type==='EnsembleResult'&&x.summary?.schema==='antenna-recovery-1.0'],
    ['dataset_name','Синтетические данные',x=>x.type==='SyntheticDataset'],
    ['run_name','Измерения запуска',x=>x.type==='RunManifest'&&x.provenance?.evaluation_measurements]
  ]) {
    const select=node('select'),empty=node('option',key==='dataset_name'?'Без отдельной ссылки':key==='run_name'?'Автоматически, если запуск однозначен':'Из выбранной оценки (если есть)');empty.value='';select.append(empty);
    for(const x of Object.values(state.project?.items||{})) {
      if(!test(x)||(key!=='run_name'&&x.schedule_hash!==o.schedule.checked_hash))continue;
      const option=node('option',x.name);option.value=x.name;select.append(option);
    }
    const field=node('label',label);field.append(select);panel.append(field);fields[key]=select;
  }
  const link=node('a','Скачать антенный отчёт (JSON)');link.download='antenna-report.json';
  const update=()=>{
    const params=new URLSearchParams();for(const [key,select] of Object.entries(fields))if(select.value)params.set(key,select.value);
    link.href=projectURL('/objects/'+encodeURIComponent(o.name)+'/tasks/antenna_report')+'?'+params.toString();
  };
  for(const select of Object.values(fields))select.addEventListener('change',update);
  update();panel.append(link);
}

async function loadAntennaQuality(){
  if(state.tab!=='science'||!['antenna_sky','antenna_coverage_time'].includes($('plot-kind').value)||!state.selected)return;
  const name=state.selected.name, projectId=state.projectId, key=projectId+'/'+name;
  if(state.antennaQualityObject===key)return;
  const ticket=(state.antennaQualityRequest||0)+1;state.antennaQualityRequest=ticket;
  const result=await api(projectURL('/objects/'+encodeURIComponent(name)+'/tasks/antenna_quality'));
  if(state.antennaQualityRequest!==ticket||state.projectId!==projectId||state.selected?.name!==name)return;
  if(result.sky_status!=='computed')throw new Error('Задайте science.sky_coverage (nside и window_s), затем пересчитайте научную оценку.');
  state.antennaQuality=result;state.antennaQualityObject=key;
  const select=$('antenna-sky-field');select.replaceChildren();
  const celestial=node('option','ICRF: все выполненные сканы');celestial.value='celestial';select.append(celestial);
  for(const station of result.station_ids){const option=node('option','Азимут/высота: '+station);option.value='station:'+station;select.append(option);}
  select.value='celestial';updatePlotControls();
}

function renderAntennaEvent(schedule){const box=$('antenna-event-summary');box.replaceChildren();const antenna=schedule.diagnostics?.antenna_event;if(antenna){const history=schedule.scenario.config.antenna_execution.history_summary;box.append(node('p',antenna.outcome==='repaired'?'Продолжение после события проверено':antenna.outcome==='complete'?'Будущих назначений нет':'Продолжение после события требует проверки'));box.append(node('p','Событие: '+antenna.event.at_utc+'. Остановка завершена на '+formatMetric(antenna.resume_s)+' с от эпохи.'));box.append(node('p','История: '+history.completed_actions+' выполненных сканов; '+history.interrupted_scans+' прерванных экспозиций с неоценённым качеством. На графике показаны история и будущее; таблица редактирует только будущее.'));if(antenna.optimization_ref)box.append(button('Открыть варианты Парето',()=>selectObject(antenna.optimization_ref)));return;}}
bind('antenna-sky-field',()=>loadPlot('science-plot',$('plot-kind').value,current().name),'change');

const operations={apply_antenna_event:'Применить событие антенной сети',allocate_antenna_windows:'Разбить антенную программу на окна',import_icrf3:'Импортировать ICRF3',generate_antenna_candidates:'Подготовить сканы из каталога'};
function operationAllowed(key,o){
 if(key==='apply_antenna_event')return o?.type==='ScheduleCandidate'&&o?.scenario?.scenario==='antennaarray';
 if(['import_icrf3','generate_antenna_candidates','allocate_antenna_windows'].includes(key))return o?.type==='ExperimentIntent'&&o?.scenario?.scenario==='antennaarray';
}
const plots={"eop_information": "Точность ПВЗ во времени", "eop_fisher": "Накопленная информация Фишера", "antenna_progress": "Накопление сканов и задержек", "antenna_scan_counts": "Состав и задержки каждого скана", "antenna_sources": "Наблюдения источников", "eop_errors": "Распределения ошибок ПВЗ", "antenna_time": "Занятость и простой сети", "antenna_retention": "Сохранение науки после событий", "antenna_participation": "Участие станций", "antenna_sky": "Покрытие неба", "antenna_coverage_time": "Покрытие неба по интервалам"};
return {operations,metricLabels:scienceMetricLabels,plots,operationAllowed,
 operationDisabled(key,o){return key==='apply_antenna_event'&&(o?.status!=='FEASIBLE'||o?.diagnostics?.check_level!=='dynamics');},
 renderOperations(o){$('antenna-event-help').hidden=!operationAllowed('apply_antenna_event',o);$('antenna-catalogue-help').hidden=!operationAllowed('generate_antenna_candidates',o);},
 renderPlan(schedule){$('antenna-event-summary').replaceChildren();if(schedule)renderAntennaEvent(schedule);},
 repairStart(schedule){const execution=schedule.scenario.config.antenna_execution;return execution?Math.ceil(execution.resume_s/schedule.scenario.time_quantum_s)*schedule.scenario.time_quantum_s:0;},
 renderScience(o){renderAntennaRecovery(o);renderAntennaNetwork(o);renderAntennaReport(o);state.antennaQuality=null;state.antennaQualityObject=null;$('antenna-sky-field').replaceChildren();},
 metricVisible(o,key,units){if(o.summary?.schema==='antenna-recovery-1.0')return Object.hasOwn(units,key);},
 defaultPlot(o){if((o.science||o).inference?.information_accumulation?.curve?.length)return 'eop_information';if(o.summary?.inference?.error_distributions||o.robustness?.inference?.error_distributions)return 'eop_errors';},
 plotAllowed(kind,o){if(Object.hasOwn(plots,kind))return o?.scenario?.scenario==='antennaarray'||o?.schedule?.scenario?.scenario==='antennaarray'||o?.summary?.inference?.error_distributions!==undefined||o?.robustness?.inference?.error_distributions!==undefined||!!(o?.science||o)?.inference?.information_accumulation;},
 plotControls(kind){const sky=['antenna_sky','antenna_coverage_time'].includes(kind);$('antenna-sky-field-label').hidden=!sky;$('antenna-sky-field').disabled=!state.antennaQuality;if(sky&&!state.antennaQuality)$('show-plot').disabled=true;},
 preparePlot:loadAntennaQuality,
 plotField(kind){if(['antenna_sky','antenna_coverage_time'].includes(kind))return $('antenna-sky-field').value;}
};
}
