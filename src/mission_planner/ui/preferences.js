/* Общие предпочтения L2 всех сценариев; только сохранённый результат checker. */
'use strict';
const SoftPreferences = (() => {
  function render(host, schedule) {
    host.replaceChildren();
    const report = schedule?.diagnostics?.soft_constraints;
    host.hidden = !report?.rules?.length;
    if (host.hidden) return;
    const make = (tag, text) => { const item = document.createElement(tag); item.textContent = text; return item; };
    host.append(make('h3', 'Предпочтения расписания'));
    const table = make('table', ''), head = make('tr', '');
    for (const title of ['Правило', 'Оценено', 'С отклонением', 'Не применено', '−Σln(s)']) head.append(make('th', title));
    const thead = make('thead', ''); thead.append(head); table.append(thead);
    const body = make('tbody', '');
    for (const row of report.rules) {
      const line = make('tr', '');
      const label = make('td', row.constraint_name || row.constraint_ref); label.title = row.constraint_ref; line.append(label);
      for (const value of [row.evaluated_count, row.penalized_count, row.not_applicable_count, row.negative_log_suitability]) {
        line.append(make('td', typeof value === 'number' && Number.isFinite(value) ? String(Number(value.toPrecision(6))) : 'Нет оценки'));
      }
      body.append(line);
    }
    table.append(body); const wrap = make('div', ''); wrap.className = 'table-wrap'; wrap.append(table); host.append(wrap);
    host.append(make('p', 'Меньше −Σln(s) — лучше по заданным предпочтениям. Отклонение не является нарушением обязательного ограничения. Не применено — цель или пара отсутствует.'));
    const guide = make('a', 'Настроить предпочтения и отдельную цель оптимизации');
    guide.href = '/reference/manual/docs/planning/SOFT_CONSTRAINTS.html'; guide.target = '_blank'; guide.rel = 'noopener'; host.append(guide);
  }
  return {render};
})();
