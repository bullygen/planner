/* Рабочая копия и структурное сравнение JSON; исходный MSB объект не меняется. */
'use strict';
globalThis.ConfigurationEditor = (() => {
  const missing = Symbol('missing');
  const own = (value, key) => value !== null && typeof value === 'object' && Object.prototype.hasOwnProperty.call(value, key);
  const kind = value => value === null ? 'null' : Array.isArray(value) ? 'array' : typeof value;
  const pointer = path => path.length ? '/' + path.map(part => String(part).replace(/~/g, '~0').replace(/\//g, '~1')).join('/') : '';

  function* differences(before, after, path = []) {
    // Один проход без матрицы выравнивания и без списка всех изменений.
    // Массивы сравниваются по индексам; ID элементов не угадываются.
    if (before === after) return;
    const oldKind = kind(before), newKind = kind(after);
    if (before !== missing && after !== missing && oldKind === newKind && newKind === 'object') {
      for (const key of Object.keys(before)) yield* differences(before[key], own(after, key) ? after[key] : missing, [...path, key]);
      for (const key of Object.keys(after)) if (!own(before, key)) yield* differences(missing, after[key], [...path, key]);
    } else if (before !== missing && after !== missing && oldKind === 'array' && newKind === 'array') {
      for (let i = 0; i < Math.max(before.length, after.length); i++)
        yield* differences(i < before.length ? before[i] : missing, i < after.length ? after[i] : missing, [...path, i]);
    } else {
      // Вставленный/удалённый контейнер раскрываем до листьев, чтобы изменения
      // каждого физического входа можно было просмотреть на отдельных страницах.
      const container = before === missing ? after : after === missing ? before : null;
      if (container !== null && typeof container === 'object' && Object.keys(container).length) {
        if (Array.isArray(container)) {
          for (let i = 0; i < container.length; i++) yield* differences(before === missing ? missing : container[i], after === missing ? missing : container[i], [...path, i]);
        } else {
          for (const key of Object.keys(container)) yield* differences(before === missing ? missing : container[key], after === missing ? missing : container[key], [...path, key]);
        }
      } else yield {path, pointer: pointer(path), kind: before === missing ? 'added' : after === missing ? 'removed' : 'changed',
                    before, after};
    }
  }

  function page(before, after, number = 0, size = 40) {
    const rows = [], counts = {added: 0, removed: 0, changed: 0}; let total = 0;
    for (const row of differences(before, after)) {
      if (total >= number * size && rows.length < size) rows.push(row);
      counts[row.kind]++; total++;
    }
    return {rows, counts, total, page: number, pages: Math.max(1, Math.ceil(total / size))};
  }

  function preview(value) {
    if (value === missing) return '— отсутствует';
    if (value !== null && typeof value === 'object') return Array.isArray(value) ? 'Массив: ' + value.length + ' элементов' : 'Объект: ' + Object.keys(value).length + ' полей';
    if (typeof value === 'string' && value.length > 200) return JSON.stringify(value.slice(0, 200)) + '… (' + value.length + ' символов)';
    return JSON.stringify(value);
  }

  function attach({editor, host, saveButton, catalogue, canWrite, changed = () => {}}) {
    const node = (tag, text) => { const element = document.createElement(tag); if (text !== undefined) element.textContent = text; return element; };
    const origin = node('p'), status = node('p'), details = node('details'), heading = node('summary', 'Сравнить с исходной версией');
    const actions = node('div'), reset = node('button', 'Вернуть исходный JSON'), viewSource = node('button', 'Показать исходный JSON');
    for (const button of [reset, viewSource]) button.type = 'button';
    actions.className = 'button-row'; actions.append(reset, viewSource);
    const source = node('textarea'); source.readOnly = true; source.hidden = true; source.className = 'code-editor compact';
    source.setAttribute('aria-label', 'Исходный JSON конфигурации');
    const table = node('table'), thead = node('thead'), labels = node('tr'), tbody = node('tbody');
    for (const title of ['Путь JSON', 'Изменение', 'Было', 'Стало']) labels.append(node('th', title));
    thead.append(labels); table.append(thead, tbody);
    const tableWrap = node('div'); tableWrap.className = 'table-wrap'; tableWrap.append(table);
    const pagination = node('div'), previous = node('button', 'Предыдущие изменения'), next = node('button', 'Следующие изменения'), position = node('span');
    previous.type = next.type = 'button'; pagination.className = 'button-row'; pagination.append(previous, position, next);
    details.append(heading, tableWrap, pagination); host.append(origin, status, actions, source, details);
    let baseline = missing, baselineText = '', baselineName = '', baselineType = '', templateText = '', active = false, currentPage = 0, timer = null, pendingBase = null;

    function working() { return ConfigurationHelp.parseEditor(editor); }
    function refresh() {
      origin.textContent = !active ? 'Объект не выбран.' : baseline === missing ? 'Новая конфигурация; исходной сохранённой версии нет.' : 'Исходная версия: ' + baselineName;
      reset.disabled = !active; viewSource.disabled = baseline === missing;
      try {
        if (!active) { saveButton.disabled = true; status.textContent = ''; tbody.replaceChildren(); pagination.hidden = true; return; }
        const current = working(), report = page(baseline, current, currentPage);
        if (currentPage >= report.pages) { currentPage = report.pages - 1; return refresh(); }
        const types = catalogue()?.configuration_types || [];
        const allowed = types.includes(current?.type) && (baseline === missing || types.includes(baselineType));
        saveButton.disabled = !canWrite() || !allowed || report.total === 0 || pendingBase !== null;
        reset.disabled = baseline !== missing && report.total === 0 && pendingBase === null;
        status.textContent = pendingBase !== null ? 'Исходная версия изменилась на сервере. Скопируйте нужные правки и нажмите «Вернуть исходный JSON», чтобы открыть обновлённую версию.' :
          !allowed ? 'Этот объект создаётся вычислительной операцией. Для изменения исходных параметров откройте научную задачу или конфигурацию.' :
          report.total ? 'Несохранённые изменения: ' + report.total + ' (добавлено ' + report.counts.added + ', удалено ' + report.counts.removed + ', изменено ' + report.counts.changed + ').' : 'Рабочая копия совпадает с исходной версией.';
        tbody.replaceChildren();
        const names = {added: 'Добавлено', removed: 'Удалено', changed: 'Изменено'};
        if (details.open) for (const row of report.rows) {
          const tr = node('tr'), path = node('td'), jump = node('button', row.pointer || '(корень)'); jump.type = 'button';
          jump.addEventListener('click', () => {
            const wanted = [...row.path];
            while (wanted.length && ConfigurationHelp.firstPath(current, wanted) === null) wanted.pop();
            const span = ConfigurationHelp.locate(editor.value, 0, wanted);
            editor.focus(); editor.setSelectionRange(span.start, span.end); changed();
          });
          path.append(jump); tr.append(path, node('td', names[row.kind]), node('td', preview(row.before)), node('td', preview(row.after))); tbody.append(tr);
        }
        previous.disabled = currentPage === 0; next.disabled = currentPage + 1 >= report.pages;
        pagination.hidden = report.total === 0;
        position.textContent = (currentPage + 1) + ' / ' + report.pages;
      } catch (error) {
        saveButton.disabled = true; status.textContent = 'Исправьте JSON перед сохранением: ' + error.message; tbody.replaceChildren(); pagination.hidden = true;
      }
    }
    function load(value, {template = false, preserve = false} = {}) {
      if (preserve && active && dirty()) {
        if (baseline !== missing) pendingBase = differences(baseline, value).next().done ? null : value;
        refresh(); return false;
      }
      pendingBase = null;
      active = value !== null;
      baseline = active && !template ? value : missing;
      baselineName = value?.name || ''; baselineType = value?.type || '';
      // Исходная строка разделяет backing storage с textarea до первого ввода;
      // исходный объект берётся из metadata проекта, не clone/materialize.
      baselineText = baseline === missing ? '' : JSON.stringify(value, null, 2);
      templateText = baseline !== missing ? baselineText : active ? JSON.stringify(value, null, 2) : '';
      editor.value = templateText; source.value = ''; source.hidden = true; viewSource.textContent = 'Показать исходный JSON'; currentPage = 0;
      refresh(); return true;
    }
    function dirty() {
      if (!active) return false;
      try { return !differences(baseline, working()).next().done; }
      catch (_) { return true; }
    }
    function prepareSave(existingNames, suffix) {
      refresh();
      if (saveButton.disabled) throw new Error('Сохранение недоступно: проверьте права, тип объекта и изменения JSON.');
      const value = working();
      if (!value || Array.isArray(value) || typeof value !== 'object' || typeof value.name !== 'string' || !value.name.trim())
        throw new Error('Укажите непустое имя объекта.');
      const name = existingNames.includes(value.name) ? value.name + '-v' + suffix : value.name;
      if (existingNames.includes(name)) throw new Error('Имя новой версии уже занято; задайте другое имя.');
      // Не меняем общий parse cache и рабочую копию до успешного ответа сервера.
      return {...value, name};
    }
    editor.addEventListener('input', () => { currentPage = 0; clearTimeout(timer); timer = setTimeout(refresh, 200); });
    details.addEventListener('toggle', refresh);
    previous.addEventListener('click', () => { currentPage--; refresh(); });
    next.addEventListener('click', () => { currentPage++; refresh(); });
    reset.addEventListener('click', () => {
      if (pendingBase !== null) load(pendingBase);
      else { editor.value = baseline === missing ? templateText : baselineText; currentPage = 0; refresh(); }
      changed();
    });
    viewSource.addEventListener('click', () => { source.hidden = !source.hidden; source.value = source.hidden ? '' : baselineText; viewSource.textContent = source.hidden ? 'Показать исходный JSON' : 'Скрыть исходный JSON'; });
    return {load, refresh, dirty, prepareSave};
  }
  return {differences, page, preview, pointer, missing, attach};
})();
