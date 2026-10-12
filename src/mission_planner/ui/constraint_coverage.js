/* Реестр общих правил: только сохранённые метаданные, без запуска моделей. */
'use strict';
const ConstraintCoverage = (() => {
  const labels = {
    without_owner: 'Правила без ответственного', without_evidence: 'Правила без источника',
    unreleased: 'Неутверждённые правила', incomplete_routines: 'Неполные процедуры',
    unformalized_violations: 'Нарушения проверки и L3 без связанного правила',
    revalidation_required: 'Требуется проверка для этой конфигурации',
    inactive_constraints: 'Правила библиотеки вне выбранного снимка',
    validation_evidence: 'Сохранённые свидетельства проверки',
    unavailable_payloads: 'Недоступные без загрузки данные', invalid_evidence: 'Несогласованные свидетельства'
  };
  const contextTypes = new Set(['ScenarioSnapshot', 'ExperimentIntent', 'ScheduleCandidate', 'TwinRunResult', 'PlanEvaluation']);

  function attach({host, context, request}) {
    let generation = 0, offset = 0;
    const make = (tag, text) => { const value = document.createElement(tag); value.textContent = text; return value; };
    const title = make('h2', 'Полнота ограничений'), status = make('p', '');
    const refresh = make('button', 'Проверить полноту правил');
    const previous = make('button', 'Предыдущие записи'), next = make('button', 'Следующие записи');
    const output = make('div', '');
    const guide = make('a', 'Как формализовать нарушение и повторно проверить правило');
    guide.href = '/reference/manual/docs/planning/CONSTRAINT_COVERAGE.html'; guide.target = '_blank'; guide.rel = 'noopener';
    for (const button of [refresh, previous, next]) button.type = 'button';
    host.append(title, status, refresh, previous, next, output, guide);

    function reset() {
      generation += 1; offset = 0; output.replaceChildren();
      const current = context();
      refresh.disabled = !current.projectId;
      previous.disabled = next.disabled = true;
      status.textContent = contextTypes.has(current.selected?.type)
        ? 'Проверка сохранённого объекта «' + current.selected.name + '». Несохранённые правки JSON в отчёт не входят.'
        : 'Выберите задачу или расписание для проверки применяемых правил. Без выбора доступна библиотека проекта.';
    }

    async function load(start) {
      const current = context(), ticket = ++generation;
      if (!current.projectId) return;
      const reference = contextTypes.has(current.selected?.type) ? current.selected.name : null;
      let url = '/api/projects/' + encodeURIComponent(current.projectId) + '/constraint-coverage?offset=' + start + '&page_size=100';
      if (reference !== null) url += '&object_name=' + encodeURIComponent(reference);
      refresh.disabled = previous.disabled = next.disabled = true;
      status.textContent = 'Чтение сохранённых правил и результатов…';
      try {
        const report = await request(url);
        if (ticket !== generation) return;
        offset = report.offset; output.replaceChildren();
        status.textContent = report.context_ref ? 'Сохранённый объект: ' + report.context_ref : 'Библиотека проекта; правила не подключаются к сценарию автоматически.';
        for (const [key, label] of Object.entries(labels)) {
          const total = report.counts[key] || 0;
          output.append(make('h3', label + ': ' + total));
          for (const row of report.items[key] || []) {
            const parts = [row.name];
            if (row.reference && row.reference !== row.name) parts.push(row.reference);
            if (row.code) parts.push(row.code + ': ' + row.message);
            if (row.source) parts.push(row.source === 'L3' ? 'Исполнение L3' : 'Проверка расписания');
            if (row.missing?.length) parts.push('Не заданы: ' + row.missing.map(x => ({preconditions: 'предусловия', effects: 'эффекты'}[x] || x)).join(', '));
            if (row.unresolved_preconditions?.length) parts.push('Нет правил: ' + row.unresolved_preconditions.join(', '));
            if (row.fields?.length) parts.push('Поля: ' + row.fields.join(', '));
            if (row.reason === 'execution_schedule_mismatch') parts.push('Исполнение относится к другому расписанию');
            if (row.schedule_hash) parts.push('План: ' + row.schedule_hash);
            output.append(make('p', parts.join(' · ')));
          }
          if (total > 0 && !(report.items[key] || []).length) output.append(make('p', 'На этой странице записей нет.'));
        }
        previous.disabled = offset === 0;
        next.disabled = !Object.values(report.counts).some(total => total > offset + report.page_size);
      } catch (error) {
        if (ticket === generation) { output.replaceChildren(); status.textContent = error.message; }
      } finally {
        if (ticket === generation) refresh.disabled = false;
      }
    }
    refresh.addEventListener('click', () => load(0));
    previous.addEventListener('click', () => load(Math.max(0, offset - 100)));
    next.addEventListener('click', () => load(offset + 100));
    reset();
    return {reset};
  }
  return {attach};
})();
