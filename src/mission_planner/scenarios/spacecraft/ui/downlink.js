/* L3 spacecraft/svlbi: геометрия ВИРК-М и интервалы БРТК из сохранённого L3. */
export function install(host) {
 const {$,state,node,formatMetric,button,current,loadPlot,renderTelemetryField,updatePlotControls}=host;
 const isSpace=o=>['spacecraft','svlbi'].includes((o?.schedule||o)?.scenario?.scenario);
 const fieldButtons=[['virk_ground_elevation_deg','Высота над горизонтом станции'],
  ['virk_azimuth_deg','Геометрические азимуты'],['virk_elevation_deg','Геометрические углы места'],
  ['virk_minimum_mean_direction_rate_deg_s','Необходимая скорость направления']];
 function reset(){ $('downlink-telemetry').hidden=true;$('downlink-window-help').hidden=true;$('downlink-telemetry-actions').replaceChildren(); }
 function renderSummary(o){
  const box=$('downlink-summary-rows');box.replaceChildren();$('downlink-summary').hidden=true;
  if(!isSpace(o))return;
  const twin=o?.type==='TwinRunResult'?o:o?.type==='PlanEvaluation'?o.twin:null;
  if(!twin)return;
  $('downlink-summary').hidden=false;
  const metrics=twin.metrics||{},units=twin.metric_units||{};
  for(const [key,label] of [['downlink_a_bytes','БРТК A, байт'],['downlink_b_bytes','БРТК B, байт'],
   ['downlinked_bytes','Уникальный объём, байт'],['downlink_input_bytes','Начальный запас + создано, байт'],
   ['downlinked_input_fraction','Передано от входного объёма, %']]){
   const raw=metrics[key],percent=key==='downlinked_input_fraction',unit=units[key];
   const known=typeof raw==='number'&&Number.isFinite(raw)&&(percent?unit==='1':['byte','bit'].includes(unit));
   const value=known?formatMetric(raw*(percent?100:unit==='bit'?1/8:1)):'—';
   const row=node('tr');row.append(node('th',label),node('td',String(value)));box.append(row);
  }
 }
 function render(){
  reset();if(!isSpace(current()))return;
  const fields=state.telemetry?.fields||[],box=$('downlink-telemetry-actions');
  $('downlink-telemetry').hidden=false;
  for(const [field,label] of fieldButtons){
   const control=button(label,async()=>{$('plot-kind').value='resources';$('plot-field').value=field;updatePlotControls();renderTelemetryField();await loadPlot('science-plot','resources',current().name);});
   control.disabled=!fields.some(item=>item.field===field);box.append(control);
  }
  box.append(button('Интервалы БРТК и точки видимости',async()=>{$('plot-kind').value='downlink_windows';updatePlotControls();await loadPlot('science-plot','downlink_windows',current().name);}));
 }
 return {plots:{downlink_windows:'БРТК и ВИРК-М: доступность'},
  metricLabels:{downlink_a_bytes:'Передано БРТК A',downlink_b_bytes:'Передано БРТК B',
   downlink_input_bytes:'Начальный запас + созданные данные',downlinked_input_fraction:'Доля переданных уникальных данных'},
  plotAllowed(kind,o){if(kind==='downlink_windows')return isSpace(o)&&['ScheduleCandidate','TwinRunResult','PlanEvaluation'].includes(o?.type);},
  plotControls(kind){$('downlink-window-help').hidden=kind!=='downlink_windows'||!isSpace(current());},
  renderSelection(o){reset();renderSummary(o);},renderScience(o){reset();renderSummary(o);},telemetryLoaded:render};
}
