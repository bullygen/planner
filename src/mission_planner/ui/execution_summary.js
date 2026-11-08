/* Первый экран результата: фактическое исполнение и явно выбранная наука. */
'use strict';
globalThis.ExecutionSummary = (() => {
  function describe(value) {
    if (value?.type !== 'PlanEvaluation') return null;
    const program=value.schedule?.scenario?.provenance?.system_program;
    const executed=value.twin ? new Set((value.twin.executed_actions||[]).map(action=>action.goal_id)) : null;
    const groups=program?.observation_goals;
    const requested=groups ? Object.keys(groups).length : null;
    const completed=groups && executed ? Object.values(groups).filter(goals=>goals.every(id=>executed.has(id))).length : null;
    const profile=value.schedule?.scenario?.profile || {};
    const insufficient=value.science?.metrics?.data_identifiable===false;
    return {feasible:value.feasible, requested, completed,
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
  }
  return {describe,render};
})();
