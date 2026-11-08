/* Сценарий svlbi и фиксированные сеансы spacecraft: L2 цепочки обслуживания, L4 изображения. */
export function install(host) {
const {$,state,node,button,bind,card,api,projectURL,formatMetric,canWrite,current,items,runOperation,selectObject,loadPlot,renderTelemetryField,updatePlotControls,operationInputAllowed,statuses,notify}=host;
function renderSvlbiReport(o){
  const panel=$('svlbi-report-export');panel.replaceChildren();
  panel.hidden=o?.type!=='PlanEvaluation'||o.schedule?.scenario?.scenario!=='svlbi';
  if(panel.hidden)return;
  const select=node('select'),empty=node('option','Из выбранной оценки (если есть)');empty.value='';select.append(empty);
  for(const item of Object.values(state.project?.items||{})){
    if(item.type!=='EnsembleResult'||!o.schedule.checked_hash||item.schedule_hash!==o.schedule.checked_hash)continue;
    const option=node('option',item.name);option.value=item.name;select.append(option);
  }
  const label=node('label','Сохранённый ансамбль');label.append(select);panel.append(label);
  const link=node('a','Скачать результат КРСДБ (JSON)');link.download='svlbi-report.json';
  const update=()=>{link.href=projectURL('/objects/'+encodeURIComponent(o.name)+'/tasks/svlbi_report')+(select.value?'?ensemble_name='+encodeURIComponent(select.value):'');};
  select.addEventListener('change',update);update();panel.append(link);
  const help=node('a','Состав отчёта и отсутствующие оценки');help.href='/reference/manual/docs/experiment/RESULTS.html';help.target='_blank';help.rel='noopener';panel.append(node('p','Неизмеренные величины сохраняются как null. Экспорт не запускает расчёт.'),help);
}
function renderSvlbiChain(schedule,object){
  const rows=$('svlbi-chain-rows');rows.replaceChildren();
  const search=$('svlbi-calibration-search');search.replaceChildren();
  const receipt=schedule.diagnostics?.svlbi_calibration_selection;
  const session=schedule.diagnostics?.session_windows||(object.type==='MissionProgress'&&schedule.scenario.scenario==='svlbi'?{history:object.history,validated_until_s:object.provenance.validated_until_s,full_horizon_s:object.allocation.intent.scenario.horizon_s}:null);
  if(session){
    search.append(node('p','Проверено исполнение до '+String(session.validated_until_s)+' с от '+schedule.scenario.epoch_utc+'. Полная длительность сеанса: '+String(session.full_horizon_s)+' с.'));
    for(const entry of session.history){
      search.append(node('p',entry.window_id+': '+(statuses[entry.status]||entry.status)+' · проверено до '+String(entry.validated_until_s)+' с','small'));
      const selection=entry.svlbi_calibration_selection;
      for(const attempt of selection?.attempts||[]){
        search.append(node('p','Калибратор '+Object.values(attempt.selected).join(', ')+': '+(statuses[attempt.status]||attempt.status)+(attempt.slew_s===undefined?'':' · развороты '+formatMetric(attempt.slew_s)+' с'),'small'));
      }
    }
    const help=node('a','Окна сеанса, продолжение расчёта и границы проверки');help.href='/reference/manual/docs/L2_scheduler/spacecraft/observations.html';help.target='_blank';help.rel='noopener';search.append(help);
  }
  if(receipt){
    search.append(node('p','Рассмотрено назначений калибраторов: '+receipt.attempts.length+' из '+receipt.combinations+'. Выбор по подтверждённому времени разворотов.'));
    for(const attempt of receipt.attempts){
      const sources=Object.values(attempt.selected).join(', ');
      search.append(node('p',sources+': '+(statuses[attempt.status]||attempt.status)+(attempt.slew_s===undefined?'':' · развороты '+formatMetric(attempt.slew_s)+' с')+(attempt.violations?.length?' · '+attempt.violations.join(', '):''),'small'));
    }
    const reasons={variability:'превышен предел изменчивости',flux:'недостаточный поток',compactness:'недостаточная компактность',angular_separation:'превышен угловой предел',measurement_time_or_band_or_window:'нет подходящего окна с актуальными измерениями',observation_contract_missing:'нет контракта скана',role_or_disabled_or_fixed_source:'не подходит роль, источник отключён или закреплён другой'};
    for(const [goal,entries] of Object.entries(receipt.excluded))for(const entry of entries.slice(0,20)){
      const why=entry.reasons.map(r=>{const [code,band]=r.split(':');return (reasons[code]||code)+(band?' ('+band+')':'');}).join(', ');
      search.append(node('p',goal+' · '+entry.source_id+': '+why,'small muted'));
    }
    const help=node('a','Настройка каталога и условий выбора');help.href='/reference/manual/docs/L2_scheduler/spacecraft/observations.html';help.target='_blank';help.rel='noopener';search.append(help);
  }
  const scans=schedule.actions.filter(a=>['science_scan','calibration_scan'].includes(a.kind)&&(schedule.scenario.scenario==='svlbi'||schedule.scenario.scenario==='spacecraft'&&a.parameters.fixed_session_id));
  rows.closest('.table-wrap').hidden=!scans.length;
  $('svlbi-chain-details').querySelector(':scope > p').hidden=!scans.length;
  $('svlbi-chain-details').querySelector('summary').textContent=session?'Окна сеанса и калибровки':'Обслуживание и калибровки КРСДБ';
  $('svlbi-chain-details').hidden=!scans.length&&!receipt&&!session;if(!scans.length)return;
  const byGoal=new Map(schedule.actions.map(a=>[a.goal_id,a]));
  const twin=object.type==='TwinRunResult'?object:object.twin, executed=new Set((twin?.executed_actions||[]).map(a=>a.goal_id));
  for(const scan of scans){
    const service=byGoal.get(scan.parameters.service_goal_id),cal=byGoal.get(scan.parameters.calibration_goal_id);
    const dependencies=[scan,service,...(scan.parameters.calibration_goal_id?[cal,byGoal.get(cal?.parameters.service_goal_id)]:[])];
    let status=dependencies.some(a=>!a)?'Цепочка неполна':twin?(dependencies.every(a=>executed.has(a.goal_id))?'Исполнено':'Исполнение не подтверждено'):schedule.status==='FEASIBLE'&&schedule.diagnostics.check_level==='dynamics'?'Проверено L3':'Требуется проверка';
    const row=node('tr');row.append(node('td',(scan.kind==='calibration_scan'?'Калибровка: ':'')+scan.name),node('td',service?service.name+' · '+service.duration_s+' с':'Нет обслуживания'),node('td',cal?cal.name+' · '+cal.target_id:scan.kind==='calibration_scan'?'Калибрует: '+(scan.parameters.calibrates_goal_ids||[]).join(', '):'Не назначена'),node('td',(scan.parameters.bands||[]).join(', ')),node('td',status));rows.append(row);
  }
}

const operations={infer_session:'Получить изображение сеанса',refresh_calibration_flux:'Обновить потоки ALMA',apply_calibration_flux:'Применить потоки к каталогу',apply_calibration_catalogue:'Подключить каталог к задаче',search_orbit_windows:'Найти орбитальные окна',materialize_orbit_window:'Создать задачу для окна',compare_orbit_windows:'Сравнить окна по L2–L4'};
function operationAllowed(key,o){
 if(key==='search_orbit_windows')return o?.type==='ExperimentIntent'&&o?.scenario?.scenario==='svlbi';
 if(key==='apply_calibration_catalogue')return o?.type==='ExperimentIntent'&&['spacecraft','svlbi'].includes(o?.scenario?.scenario);
 if(key==='refresh_calibration_flux')return o?.type==='DataProduct'&&operationInputAllowed(key,o)||['spacecraft','svlbi'].includes(o?.scenario?.scenario);
 if(key==='infer_session')return o?.scenario?.scenario==='spacecraft'&&o.fidelity==='mixed_single_dish_and_visibility';
}
const plots={uv:'Покрытие пространственных частот',image:'Восстановленное изображение',beam:'Грязная диаграмма'};
return {operations,operationAllowed,plots,
 renderScience:renderSvlbiReport,
 renderOperations(o){$('session-image-help').hidden=!(o?.type==='SyntheticDataset'&&operationAllowed('infer_session',o));$('orbit-window-help').hidden=!(operationInputAllowed('materialize_orbit_window',o)||operationAllowed('search_orbit_windows',o));$('calibration-flux-help').hidden=!operationAllowed('refresh_calibration_flux',o);},
 renderPlan(schedule,o){$('svlbi-chain-details').hidden=true;if(schedule)renderSvlbiChain(schedule,o);},
 defaultPlot(o){const science=o?.science||o;if(science?.inference?.reconstructed_image)return 'image';if(science?.fidelity==='geometry_only')return 'uv';},
 plotAllowed(kind,o){if(Object.hasOwn(plots,kind)){const fidelity=(o?.science||o)?.fidelity;return fidelity==='visibility_and_image'||fidelity==='geometry_only'&&kind!=='image';}}
};
}
