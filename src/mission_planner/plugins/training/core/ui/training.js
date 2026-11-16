/* Training §§41,46: сохранённые данные; приборы и расчёты не вызываются. */
export function install(host) {
  const {$,state,node,button,items,selectObject,projectURL,formatMetric}=host;
  const finite=value=>typeof value==='number'&&Number.isFinite(value);
  const show=value=>value===null||value===undefined||(typeof value==='number'&&!finite(value))
    ? 'Нет данных' : typeof value==='boolean'?(value?'Да':'Нет'):String(formatMetric(value));
  const stages={gds_imitation_pretrain:'Имитация учителя',simulator_value_training:'Физические исходы',pairwise_ranking:'Ранжирование'};
  const splits={train:'Train',validation:'Validation',test:'Test',ood_test:'OOD test'};

  function table(parent,title,headers,rows) {
    // В DOM только одна страница; исходные данные проекта не меняются.
    const section=node('section'),wrap=node('div',undefined,'table-wrap');
    const grid=node('table'),controls=node('div',undefined,'button-row');
    section.append(node('h3',title),wrap,controls);wrap.append(grid);parent.append(section);let offset=0;
    function draw() {
      grid.replaceChildren();controls.replaceChildren();
      const head=node('tr');for(const text of headers)head.append(node('th',text));grid.append(head);
      for(const values of rows.slice(offset,offset+100)) {
        const row=node('tr');
        for(const value of values) {
          const cell=node('td');
          if(value&&typeof value.append==='function')cell.append(value);else cell.textContent=show(value);
          row.append(cell);
        }
        grid.append(row);
      }
      if(!rows.length)controls.append(node('p','Нет сохранённых данных.','muted'));
      if(rows.length>100) {
        controls.append(node('span',`${offset+1}–${Math.min(offset+100,rows.length)} из ${rows.length}`));
        const previous=button('Предыдущие 100',()=>{offset-=100;draw();});previous.disabled=offset===0;
        const next=button('Следующие 100',()=>{offset+=100;draw();});next.disabled=offset+100>=rows.length;
        controls.append(previous,next);
      }
    }
    draw();
  }

  function renderDataset(object,panel) {
    let manifest=object?.type==='DatasetManifest'?object.manifest:object?.dataset_manifest;
    if(!manifest&&object?.type==='ModelRegistryEntry')manifest=items().find(item=>item.type==='DatasetManifest'
      &&item.manifest?.dataset_id===object.contract?.training_dataset_id)?.manifest;
    if(!manifest)return;
    table(panel,'Состав датасета',['Показатель','Количество'],[
      ['Исходные задачи',manifest.instance_count],['Эпизоды',manifest.episode_count],
      ['Эпизоды с результатом L3',manifest.expensive_rollout_count],['Native вызовы',manifest.statistics?.full_native_calls],
      ['Prefix',manifest.prefix_count],['Пары для ранжирования',manifest.ranking_pair_count]]);
    table(panel,'Источники планов',['generator_id','Эпизоды'],Object.entries(manifest.sources||{}));
    table(panel,'Разделение датасета',['Split','Эпизоды','С результатом L3'],Object.entries(splits).map(([key,label])=>[
      label,manifest.splits?.[key],manifest.measured_by_split?.[key]??manifest.statistics?.measured_by_split?.[key]]));
    panel.append(node('p','Количество результатов L3 включает выбранные цифровые двойники. Оно не означает число SOAP-labelled примеров.','muted'));
  }

  function renderLosses(object,panel) {
    if(object?.type!=='TrainingRun')return;
    table(panel,'Ошибки по эпохам',['Стадия','Эпоха','Train loss','Validation loss','Train samples','Validation samples'],
      (object.metrics?.history||[]).map(row=>[stages[row.stage]||row.stage,row.epoch,row.train?.loss,row.validation?.loss,row.train?.samples,row.validation?.samples]));
    table(panel,'Выбранные checkpoint',['Стадия','Эпоха','Validation loss'],
      Object.entries(object.metrics?.best||{}).map(([stage,value])=>[stages[stage]||stage,value.epoch,value.loss]));
    panel.append(node('p','Policy accuracy и top-k accuracy пока не измеряются. Loss не заменяет эти показатели.','muted'));
  }

  function renderBenchmark(object,panel) {
    if(object?.type!=='BenchmarkRun')return;
    const metrics=object.metrics||{},algorithms=metrics.algorithms||{};
    const outer=metrics.role==='l1'||object.configuration?.role==='l1';
    panel.append(node('h3','Сравнение с базовым планировщиком'),node('p',metrics.passed===true
      ? 'Критерии этого benchmark пройдены. Допуск модели проверяется отдельно.'
      : metrics.passed===false?'Критерии этого benchmark не пройдены.':'Результат проверки критериев не сохранён.'));
    table(panel,'Test: одинаковые исходные задачи',['Метод','Задачи',outer?'Непустой фронт, доля':'L2 допустимо, доля',
      outer?'Физически допустимый фронт, доля':'Успех L3, доля','Медиана времени, с','95-й перцентиль, с','Native вызовы'],
      ['gds','learned'].map(key=>{const x=algorithms[key]||{};return [key==='gds'?(outer?'Классический поиск L1':'Базовый планировщик'):'Обученная модель',x.instances,
        x.structural_feasible_fraction,x.physical_success_fraction,x.wall_time_p50_s,x.wall_time_p95_s,x.full_native_calls];}));
    const baseline=metrics.native_calls?.gds,learned=metrics.native_calls?.learned;
    table(panel,'Вызовы симулятора и fallback',['Показатель','Значение'],[
      ['Сэкономлено native вызовов (baseline − learned)',finite(baseline)&&finite(learned)?baseline-learned:null],
      ['Test: задачи',metrics.test_instances],['OOD test: задачи',metrics.ood_instances],['Fallback: задачи',metrics.fallback_count]]);
    panel.append(node('p','Разность вызовов учитывает test и OOD test; отрицательное значение означает дополнительные вызовы.','muted'));
    table(panel,'Критерии benchmark',['Критерий','Пройден'],Object.entries(metrics.gates||{}));
    for(const split of ['test','ood_test']) {
      const diagnostics=metrics.model_diagnostics?.splits?.[split];if(!diagnostics)continue;
      table(panel,`${splits[split]}: прогнозы и OOD`,['Показатель','Эпизоды'],[
        ['Проверено',diagnostics.counts?.episodes],['Прогноз получен',diagnostics.counts?.predicted],['OOD обнаружен',diagnostics.counts?.ood_detected]]);
      table(panel,`${splits[split]}: Spearman по семействам`,['Выход модели','Семейства','Среднее ρ','Интервал'],
        Object.entries(diagnostics.ranking_family_mean||{}).map(([name,value])=>[name,value.families,value.mean,value.interval?.map(show).join(' … ')]));
      for(const [head,calibration] of Object.entries(diagnostics.calibration||{})) {
        const name=({p_structural_feasible:'Допустимость L2',p_simulation_success:'Успех L3'})[head]||head;
        table(panel,`${splits[split]}: ${name}`,['Эпизоды','Brier score'],[[calibration.episodes,calibration.brier]]);
        table(panel,`${name}: калибровка вероятностей`,['Нижний край','Верхний край','Эпизоды','Средний прогноз','Наблюдаемая доля успеха'],
          (calibration.bins||[]).map(row=>[row.lower,row.upper,row.count,row.mean_predicted,row.fraction_positive]));
      }
    }
    if(!metrics.model_diagnostics)panel.append(node('p','Корреляция рангов и калибровка вероятностей не сохранены.','muted'));
    // Большие records скачиваются по явному действию, не помещаются в DOM.
    const reference=object.artifacts?.find(ref=>ref.role===(outer?'outer-benchmark-results':'benchmark-results'));
    if(reference?.relative_path&&!reference.relative_path.startsWith('/')&&!reference.relative_path.split('/').some(part=>part==='..')) {
      const link=node('a','Скачать полный benchmark с ссылками на исходные задачи и планы');
      link.href=projectURL('/files/'+reference.relative_path.split('/').map(encodeURIComponent).join('/'));link.download='benchmark.json';panel.append(link);
    }
    panel.append(node('p','Для подробного разбора выберите запись в скачанном benchmark и откройте сохранённые планы по её ссылкам.','muted'));
  }

  function renderTraining() {
    const panel=$('training-summary');if(!panel)return;panel.replaceChildren();
    renderDataset(state.selected,panel);renderLosses(state.selected,panel);renderBenchmark(state.selected,panel);
    const states={EXPERIMENTAL:'Экспериментальная',VALIDATED:'Проверенная',PRODUCTION:'Рабочая',REJECTED:'Отклонённая',RETIRED:'Выведена из работы'};
    table(panel,'Реестр моделей',['Модель','Статус','Hash весов'],items().filter(item=>item.type==='ModelRegistryEntry').map(item=>[
      button(item.name,()=>selectObject(item.name)),states[item.state]||item.state,item.contract?.weights_sha256]));
  }

  function jobsChanged() {
    const panel=$('training-jobs-summary');if(!panel)return;panel.replaceChildren();if(!state.projectId)return;
    const operations=new Set(state.resources?.training_operations||[]);
    const jobs=(state.jobs||[]).filter(job=>job.project_id===state.projectId&&operations.has(job.operation));
    table(panel,'Учебные задания проекта',['Операция','Состояние','Стадия','Готово','Всего','Эпоха'],jobs.map(job=>[
      host.operationLabel?.(job.operation)||job.operation,host.statuses[job.status]||job.status,
      stages[job.progress?.stage]||host.operationLabel?.(job.progress?.stage)||job.progress?.stage,
      job.progress?.completed,job.progress?.total,job.progress?.epoch]));
    panel.append(node('p','Отдельная очередь SOAP workers, скорость генерации rollout и загрузка GPU пока не измеряются. Состояния выше относятся к заданиям сервиса.','muted'));
  }

  return {operations:{training_project:'Сохранить состав учебного проекта',training_project_files:'Создать файловую структуру проекта'},
    renderTraining,jobsChanged,renderSelection:()=>{renderTraining();jobsChanged();}};
}
