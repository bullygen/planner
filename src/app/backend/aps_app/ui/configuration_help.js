/* Контекст JSON: точный путь с индексами, MSB metadata и сценарные описания. */
'use strict';
globalThis.ConfigurationHelp = (() => {

  const own = (value, key) => value !== null && typeof value === 'object' && Object.prototype.hasOwnProperty.call(value, key);
  const same = (a, b) => a.length === b.length && a.every((part, i) => part === b[i]);
  const matches = (pattern, path) => pattern.length === path.length && pattern.every((part, i) => part === '*' || part === String(path[i]));
  const parsedEditors = new WeakMap();

  function parseEditor(editor) {
    // Одна разобранная рабочая копия на textarea для справки и diff.
    const previous = parsedEditors.get(editor);
    if (previous?.text === editor.value) return previous.value;
    parsedEditors.delete(editor);
    const value = JSON.parse(editor.value);
    parsedEditors.set(editor, {text: editor.value, value});
    return value;
  }

  function locate(text, offset, wanted = null) {
    // JSON уже проверен JSON.parse. Храним только текущий стек и выбранный
    // диапазон, а не индекс всех элементов больших каталогов/массивов.
    let index = 0, found = null;
    const whitespace = () => { while (index < text.length && /\s/.test(text[index])) index++; };
    const string = () => {
      const start = index++;
      while (index < text.length) {
        if (text[index] === '\\') index += 2;
        else if (text[index++] === '"') return [start, index];
      }
      throw new Error('Незавершённая строка JSON');
    };
    const remember = (path, start, end, keyStart = start) => {
      if (wanted ? same(path, wanted) : offset >= keyStart && offset <= end) {
        if (!found || path.length >= found.path.length) found = {path, start, end, keyStart};
      }
    };
    function value(path, keyStart) {
      whitespace();
      const start = index, symbol = text[index];
      if (symbol === '{') {
        index++; whitespace();
        if (text[index] !== '}') while (index < text.length) {
          const [begin, end] = string(), key = JSON.parse(text.slice(begin, end));
          whitespace(); index++; // двоеточие, проверенное JSON.parse
          value([...path, key], begin); whitespace();
          if (text[index] !== ',') break;
          index++; whitespace();
        }
        index++;
      } else if (symbol === '[') {
        index++; whitespace(); let item = 0;
        if (text[index] !== ']') while (index < text.length) {
          value([...path, item++]); whitespace();
          if (text[index] !== ',') break;
          index++; whitespace();
        }
        index++;
      } else if (symbol === '"') string();
      else while (index < text.length && !/[\s,\]}]/.test(text[index])) index++;
      remember(path, start, index, keyStart ?? start);
    }
    whitespace(); value([]);
    return found || {path: [], start: 0, end: text.length, keyStart: 0};
  }

  function stepOwner(step, catalogue) {
    if (!step || typeof step !== 'object' || !own(catalogue?.operations, step.operation)) return null;
    // MSB сначала читает attributes, затем прямые аргументы их перекрывают.
    const task = own(step, 'task') ? step.task : step.attributes?.task;
    return step.operation === 'run_task' && own(catalogue?.tasks, task) ? 'task:' + task : 'operation:' + step.operation;
  }

  function contextAt(root, path, owner = null, scenarioOverride = '', knownTypes = null, catalogue = null) {
    // Ближайший объект с MSB type задаёт относительный путь. Вложенный
    // ScenarioSnapshot переопределяет сценарий своего родителя.
    let value = root, base = [], type = typeof owner === 'string' ? owner : typeof root?.type === 'string' ? root.type : '', scenario = '', format = '', pipelineBase = null, stepBase = null, shadowed = false;
    const inspect = prefix => {
      if (!value || typeof value !== 'object') return;
      if (typeof value.scenario === 'string' && value.scenario) scenario = value.scenario;
      else if (typeof value.scenario?.scenario === 'string' && value.scenario.scenario) scenario = value.scenario.scenario;
      // В аргументе операции может лежать полноценный MSB объект (entity,
      // scenario, contract, feedback). Его поля принадлежат собственному типу.
      if ((!owner || stepBase || (typeof owner === 'string' && (owner.startsWith('operation:') || owner.startsWith('task:')) && prefix.length > 0)) &&
          typeof value.type === 'string' && (!knownTypes || own(knownTypes, value.type))) {
        type = value.type; base = prefix; format = typeof value.format_id === 'string' ? value.format_id : '';
      }
      if (type === 'PipelineDefinition' && value.type === 'PipelineDefinition') pipelineBase = prefix;
      // Декларация общего MSB DAG: только шаги известного PipelineDefinition,
      // только операции/задачи установленного каталога. Свободный JSON с ключом
      // operation не становится вызовом, а физические поля остаются у плагина.
      if (pipelineBase && prefix.length === pipelineBase.length + 2 &&
          prefix[pipelineBase.length] === 'steps' && pipelineBase.every((key, i) => key === prefix[i])) {
        const delegated = stepOwner(value, catalogue);
        if (delegated) {
          const field = path[prefix.length];
          const controls = ['operation', 'obj', 'method', 'after', 'name', 'attributes'];
          if (controls.includes(field) && (field !== 'attributes' || path.length === prefix.length + 1)) {
            type = 'PipelineDefinition'; base = pipelineBase;
          } else {
            const argument = field === 'attributes' ? path[prefix.length + 1] : field;
            shadowed = field === 'attributes' && !controls.includes(argument) && own(value, argument);
            type = value.operation === 'run_task' && argument === 'task' ? 'operation:run_task' : delegated;
            format = ''; stepBase = prefix;
            base = field === 'attributes' ? [...prefix, 'attributes'] : prefix;
          }
        }
      }
    };
    inspect([]);
    for (let i = 0; i < path.length; i++) {
      if (!own(value, path[i])) break;
      value = value[path[i]]; inspect(path.slice(0, i + 1));
    }
    return {owner: type, base, path: path.slice(base.length), scenario: scenarioOverride || scenario, scenarioOverride, format, stepBase, shadowed};
  }

  function relevant(catalogue, context) {
    return (catalogue?.configuration_help?.entries || []).filter(row => row.owner === context.owner && (!row.formats?.length || row.formats.includes(context.format)) &&
      (!row.scenarios.length || row.scenarios.includes(context.scenario)));
  }

  function describe(catalogue, context) {
    const rows = relevant(catalogue, context);
    const path = [...context.path];
    let match = rows.find(row => matches(row.path, path));
    // Элемент документированного вектора/матрицы получает описание массива,
    // но неизвестный именованный ключ не наследует его как своё описание.
    while (!match && typeof path[path.length - 1] === 'number') {
      path.pop(); match = rows.find(row => matches(row.path, path));
    }
    const warning = context.shadowed ? 'Этот аргумент перекрыт одноимённым полем шага вне attributes. ' : '';
    if (match) return {...match, description: warning + match.description, coverage: 'documented'};
    const key = context.path[0], description = catalogue?.field_descriptions?.[context.owner]?.[key];
    if (description) return {description: warning + description, coverage: context.path.length === 1 ? 'documented' : 'section', unit: null, layer: null};
    return {description: warning + 'Для этого поля пока нет отдельного описания. Проверьте контракт выбранного плагина в документации.', coverage: 'missing'};
  }

  function firstPath(root, pattern) {
    if (!pattern.length) return [];
    if (root === null || typeof root !== 'object') return null;
    const [part, ...rest] = pattern;
    const keys = part === '*' ? Object.keys(root) : [part];
    for (const key of keys) {
      if (!own(root, key)) continue;
      const suffix = firstPath(root[key], rest);
      if (suffix !== null) return [Array.isArray(root) ? Number(key) : key, ...suffix];
    }
    return null;
  }

  function searchable(catalogue, root, current) {
    function operationRows(context, step, base) {
      return relevant(catalogue, context).map(row => {
        const nested = step?.attributes && typeof step.attributes === 'object' && !own(step, row.path[0]);
        return {...row, base: nested ? [...base, 'attributes'] : base, scenario: context.scenario};
      });
    }
    if ((current.owner.startsWith('operation:') || current.owner.startsWith('task:'))) {
      if (current.stepBase) {
        const step = current.stepBase.reduce((value, key) => value?.[key], root);
        return operationRows(current, step, current.stepBase);
      }
      return relevant(catalogue, current).map(row => ({...row, base: current.base, scenario: current.scenario}));
    }
    const rows = [], seen = new Set();
    function visit(value, base) {
      if (!value || typeof value !== 'object') return;
      const context = contextAt(root, base, null, current.scenarioOverride || '', catalogue?.fields, catalogue);
      if (typeof value.type === 'string' && own(catalogue?.fields, value.type)) {
        for (const row of relevant(catalogue, context)) {
          const identity = JSON.stringify(base) + ':' + row.owner + ':' + row.path.join('/') + ':' + row.scenarios.join(',') + ':' + context.scenario;
          if (!seen.has(identity)) { seen.add(identity); rows.push({...row, base, scenario: context.scenario}); }
        }
        // Проходим только структуру MSB. Числовые payload и свободные config
        // не превращаются в индекс: поиск не дублирует большие массивы.
        for (const [key, child] of Object.entries(value)) {
          if (child && typeof child === 'object' && own(catalogue?.fields, child.type)) visit(child, [...base, key]);
          else if (value.type === 'PipelineDefinition' && key === 'steps' && child && typeof child === 'object') {
            for (const [name, step] of Object.entries(child)) {
              const owner = stepOwner(step, catalogue);
              if (owner) {
                const stepBase = [...base, key, name];
                rows.push(...operationRows({...context, owner}, step, stepBase));
                for (const [argument, input] of Object.entries(step)) {
                  if (own(catalogue?.fields, input?.type)) visit(input, [...stepBase, argument]);
                  else if (argument === 'attributes' && input && typeof input === 'object') {
                    for (const [field, item] of Object.entries(input)) if (own(catalogue?.fields, item?.type)) visit(item, [...stepBase, argument, field]);
                  }
                }
              }
            }
          } else if (key === 'items' && child && typeof child === 'object') {
            for (const [name, item] of Object.entries(child)) if (own(catalogue?.fields, item?.type)) visit(item, [...base, key, name]);
          } else if (Array.isArray(child) && own(catalogue?.fields, child[0]?.type)) {
            for (let i = 0; i < child.length; i++) if (own(catalogue?.fields, child[i]?.type)) visit(child[i], [...base, key, i]);
          }
        }
      }
    }
    if (own(catalogue?.fields, root?.type)) visit(root, []);
    else if (root && typeof root === 'object') {
      // Только непосредственно переданные typed аргументы; большие свободные
      // словари и числовые payload не обходятся для построения индекса.
      for (const [key, value] of Object.entries(root)) if (own(catalogue?.fields, value?.type)) visit(value, [key]);
    }
    return rows;
  }

  function attach({editor, host, catalogue, owner = () => null, operations = null, subject = () => null, canWrite = () => true, project = () => null}) {
    const element = (tag, text) => { const value = document.createElement(tag); if (text !== undefined) value.textContent = text; return value; };
    const heading = element('h3', 'Справка по параметру'), instruction = element('p', 'Поставьте курсор на ключ или значение JSON.');
    const pathBox = element('code'), detail = element('p'), units = element('p'), guide = element('a', 'Описание модели и параметров');
    pathBox.className = 'parameter-path'; guide.target = '_blank'; guide.rel = 'noopener';
    let scenarioNames = {};
    const scenario = element('select'), scenarioLabel = element('label', 'Сценарий справки');
    function refreshScenarioNames(meta) {
      const names = meta?.scenario_labels || {};
      if (scenario.children.length && JSON.stringify(names) === JSON.stringify(scenarioNames)) return;
      const selected = scenario.value; scenarioNames = names; scenario.replaceChildren();
      for (const [key, name] of [['', 'Из конфигурации'], ...Object.entries(names)]) {
        const option = element('option', name); option.value = key; scenario.append(option);
      }
      scenario.value = Object.hasOwn(names, selected) ? selected : '';
    }
    refreshScenarioNames(null);
    scenarioLabel.append(scenario);
    const operation = operations ? element('select') : null;
    if (operation) { const label = element('label', 'Операция для справки'); label.append(operation); host.append(label); }
    const formHost=operation && globalThis.InputFormEditor ? element('div') : null;
    if(formHost)host.append(formHost);
    const form=formHost?InputFormEditor.attach({host:formHost,editor,catalogue,canWrite,project,
      formProvider:()=>InputFormEditor.operationForm(catalogue(),operation.value,subject()),
      notice:'Обязательные поля отмечены *. Параметры проверяются перед запуском.'}):null;
    const search = element('input'), searchLabel = element('label', 'Найти параметр'); search.type = 'search'; searchLabel.append(search);
    const listing = element('div'), status = element('p'); listing.className = 'parameter-list';
    host.append(heading, instruction, scenarioLabel, pathBox, detail, units, guide, searchLabel, status, listing);
    let lastText = null, root = null, selected = null, timer = null;

    function refresh() {
      const meta = catalogue();
      refreshScenarioNames(meta);
      if (operation) {
        const available = operations(), previous = operation.value;
        operation.replaceChildren();
        for (const [key, name] of available) { const option = element('option', name); option.value = key; operation.append(option); }
        if (available.some(([key]) => key === previous)) operation.value = previous;
      }
      form?.refresh();
      try {
        if (lastText !== editor.value) { root = parseEditor(editor); lastText = editor.value; }
        const location = locate(editor.value, editor.selectionStart || 0);
        const selectedOwner = operation ? (meta?.tasks?.[operation.value] ? 'task:' : 'operation:') + operation.value : owner();
        const context = contextAt(root, location.path, selectedOwner, scenario.value, meta?.fields, meta);
        pathBox.textContent = '/' + location.path.map(part => String(part).replace(/~/g, '~0').replace(/\//g, '~1')).join('/');
        const row = selected || describe(meta, context);
        detail.textContent = (row.coverage === 'section' ? 'Описание раздела; этот вложенный ключ ещё не описан отдельно. ' : '') + row.description;
        units.textContent = [row.layer, row.unit ? 'Единицы: ' + row.unit : '',
          (row.scenario || context.scenario) ? (scenarioNames[row.scenario || context.scenario] || row.scenario || context.scenario) : ''].filter(Boolean).join(' · ');
        const safeGuide = row.guide && /^[A-Za-z0-9_-]+(?:\/[A-Za-z0-9_-]+)*\.md$/.test(row.guide);
        guide.hidden = !meta?.manual_url || !safeGuide;
        if (safeGuide) guide.href = '/reference/manual/docs/planner/' + row.guide.replace(/\.md$/, '.html');
        const query = search.value.trim().toLocaleLowerCase('ru');
        const all = searchable(meta, root, context).filter(item => (item.path.join('.') + ' ' + item.description).toLocaleLowerCase('ru').includes(query));
        listing.replaceChildren();
        status.textContent = all.length ? 'Найдено описаний: ' + all.length : 'Для выбранного типа и сценария описаний не найдено.';
        for (const item of all) {
          const button = element('button', [...item.base, ...item.path].join('.')); button.type = 'button';
          button.addEventListener('click', () => {
            selected = {...item, coverage: 'documented'};
            const path = firstPath(root, [...item.base, ...item.path]);
            if (path !== null) {
              const span = locate(editor.value, 0, path);
              editor.focus(); editor.setSelectionRange(span.start, span.end);
            }
            refresh();
          });
          listing.append(button);
        }
      } catch (error) {
        root = null; lastText = null; selected = null;
        detail.textContent = editor.value.trim() ? 'Исправьте синтаксис JSON, чтобы показать путь и описание: ' + error.message : 'Выберите объект или откройте JSON конфигурации.';
        pathBox.textContent = ''; units.textContent = ''; guide.hidden = true; listing.replaceChildren(); status.textContent = '';
      }
    }
    const update = () => { selected = null; refresh(); };
    editor.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(update, 200); });
    for (const event of ['click', 'keyup', 'select']) editor.addEventListener(event, update);
    scenario.addEventListener('change', update); search.addEventListener('input', update);
    if (operation) operation.addEventListener('change', update);
    return {refresh: update};
  }

  return {locate, contextAt, relevant, describe, firstPath, searchable, parseEditor, attach};
})();
