/* Выбор установленных вычислителей в той же рабочей копии конфигурации. */
'use strict';
globalThis.ModuleSelector = (() => {
  const roles = [['outer', 'L1 · Оптимизация'], ['scheduler', 'L2 · Расписание'],
    ['twin', 'L3 · Цифровой двойник'], ['observation', 'L4 · Измерения'], ['science', 'L4 · Обработка'],
    ['training', 'L5 · Обучение']];
  const own = (value, key) => Object.prototype.hasOwnProperty.call(value || {}, key);
  function scene(value) {
    return value?.type === 'ExperimentIntent' ? value.scenario : value?.type === 'ScenarioSnapshot' ? value : null;
  }
  function replaceScene(value, next) {
    return value.type === 'ExperimentIntent' ? {...value, scenario: next} : next;
  }
  function choices(value, catalogue, kind) {
    const current = scene(value);
    return current ? (catalogue?.engines || []).filter(engine => engine.kind === kind && engine.scenarios.includes(current.scenario)) : [];
  }
  function select(value, catalogue, kind, id) {
    const current = scene(value);
    if (!current || !roles.some(role => role[0] === kind)) throw new Error('Выберите научную задачу.');
    if (id && !choices(value, catalogue, kind).some(engine => engine.plugin_id === id)) throw new Error('Модуль не поддерживает эту задачу.');
    if (!id && !['observation', 'science', 'training'].includes(kind)) throw new Error('Выберите установленный модуль.');
    if (kind === 'training') {
      const config = {...current.config};
      if (id) config.training_module = id; else delete config.training_module;
      return replaceScene(value, {...current, config});
    }
    const profile = {...current.profile, [kind]: id};
    if (!id && ['observation', 'science'].includes(kind)) Object.assign(profile, {observation: '', science: ''});
    return replaceScene(value, {...current, profile});
  }
  function parameter(value, id, name, next) {
    const current = scene(value);
    if (!current) throw new Error('Выберите научную задачу.');
    const config = current.config || {}, all = config.module_parameters || {};
    const parameters = {...all[id], [name]: next};
    if (next === undefined) delete parameters[name];
    return replaceScene(value, {...current, config: {...config, module_parameters: {...all, [id]: parameters}}});
  }
  function decode(text, schema) {
    if (!text.trim()) return undefined;
    if (schema.type === 'string' && !schema.enum) return text;
    const value = JSON.parse(text);
    if (schema.type === 'integer' && !Number.isInteger(value)) throw new Error('Нужно целое число.');
    if (['integer', 'number'].includes(schema.type) && (typeof value !== 'number' || !Number.isFinite(value))) throw new Error('Нужно конечное число.');
    return value;
  }
  function settingsSchema(rule, value, catalogue) {
    const spec=rule['x-module-settings']; if(!spec)return rule;
    const properties={...rule.properties}, available=(catalogue?.engines || []).filter(engine=>
      engine.kind===spec.kind && engine.scenarios.includes(spec.scenario) &&
      (properties[spec.mode]?.enum || Object.keys(engine.capabilities?.optimizer_modes || {}))
        .some(mode=>Object.hasOwn(engine.capabilities?.optimizer_modes || {},mode)));
    const selected=value?.[spec.engine] ?? properties[spec.engine]?.default;
    const engine=available.find(item=>item.plugin_id===selected);
    properties[spec.engine]={...properties[spec.engine],enum:available.map(item=>item.plugin_id),
      'x-enum-labels':Object.fromEntries(available.map(item=>[item.plugin_id,
        item.capabilities?.title || item.capabilities?.description?.split('\n')[0] || item.name || item.plugin_id]))};
    const modes=engine?.capabilities?.optimizer_modes || {};
    properties[spec.mode]={...properties[spec.mode],enum:(properties[spec.mode]?.enum || Object.keys(modes)).filter(mode=>Object.hasOwn(modes,mode))};
    const mode=value?.[spec.mode] ?? properties[spec.mode]?.default;
    properties[spec.parameters]={...properties[spec.parameters],...(modes[mode] || {properties:{}})};
    return {...rule,properties};
  }
  function attach({host, editor, catalogue, canWrite, changed = () => {}}) {
    const node = (tag, text) => { const result = document.createElement(tag); if (text !== undefined) result.textContent = text; return result; };
    let stamp = '';
    function write(change) {
      if (!canWrite()) return;
      const value = ConfigurationHelp.parseEditor(editor);
      editor.value = JSON.stringify(change(value), null, 2);
      editor.dispatchEvent(new Event('input', {bubbles: true}));
      changed();
    }
    function refresh() {
      let value;
      try { value = ConfigurationHelp.parseEditor(editor); } catch (_) { host.hidden = true; stamp = ''; return; }
      const current = scene(value), catalog = catalogue();
      if (!current || !catalog) { host.hidden = true; stamp = ''; return; }
      const editable = canWrite() && (catalog.configuration_types || []).includes(value.type);
      const nextStamp = JSON.stringify([current.scenario, current.profile, current.config?.module_parameters, current.config?.training_module, editable, catalog.engines]);
      host.hidden = false;
      if (nextStamp === stamp) return;
      stamp = nextStamp;
      const focused = document.activeElement?.dataset?.moduleField;
      host.replaceChildren(node('h3', 'Вычислительные модули'));
      host.append(node('p', 'Выбор и параметры входят в новую версию задачи. Сохраните её общей кнопкой редактора.'));
      const grid = node('div'); grid.className = 'module-grid'; host.append(grid);
      for (const [kind, title] of roles) {
        const group = node('fieldset'), legend = node('legend', title), label = node('label', 'Модуль'), control = node('select');
        const available = choices(value, catalog, kind);
        const selected = (kind === 'training' ? current.config?.training_module : current.profile?.[kind]) || '';
        control.dataset.moduleField = kind; control.setAttribute('aria-label', title);
        const empty = node('option', ['observation', 'science', 'training'].includes(kind) ? 'Выключено' : 'Выберите модуль'); empty.value = ''; control.append(empty);
        for (const engine of available) {
          const option = node('option', engine.capabilities?.title || engine.capabilities?.description?.split('\n')[0] || engine.name || engine.plugin_id);
          option.value = engine.plugin_id; control.append(option);
        }
        if (selected && !available.some(engine => engine.plugin_id === selected)) {
          const missing = node('option', selected + ' · не установлен'); missing.value = selected; missing.disabled = true; control.append(missing);
        }
        control.value = selected; control.disabled = !editable;
        control.addEventListener('change', () => write(draft => select(draft, catalogue(), kind, control.value)));
        label.append(control); group.append(legend, label); grid.append(group);
        const engine = available.find(item => item.plugin_id === selected), schema = engine?.capabilities?.parameters_schema;
        for (const [key, rule] of Object.entries(schema?.properties || {})) {
          const field = node('label', (rule.title || key) + (rule['x-unit'] ? ', ' + rule['x-unit'] : ''));
          const input = node(rule.enum || rule.type === 'boolean' ? 'select' : ['array', 'object'].includes(rule.type) ? 'textarea' : 'input');
          input.dataset.moduleField = kind + ':' + key; input.disabled = !editable;
          input.setAttribute('aria-label', title + ': ' + (rule.title || key));
          if (input.tagName.toLowerCase() === 'select') {
            const unset = node('option', 'По умолчанию'); unset.value = ''; input.append(unset);
            for (const item of rule.enum || [true, false]) { const option = node('option', String(item)); option.value = JSON.stringify(item); input.append(option); }
          } else if (['integer', 'number'].includes(rule.type)) {
            input.type = 'number'; input.step = rule.type === 'integer' ? '1' : 'any';
            if (rule.minimum !== undefined) input.min = rule.minimum;
            if (rule.maximum !== undefined) input.max = rule.maximum;
          } else if (input.tagName.toLowerCase() === 'input') input.type = 'text';
          const saved = current.config?.module_parameters?.[selected] || {};
          const actual = own(saved, key) ? saved[key] : rule.default;
          input.value = actual === undefined ? '' : rule.type === 'string' && !rule.enum ? actual : JSON.stringify(actual);
          const error = node('small'); error.className = 'error'; error.setAttribute('role', 'status');
          input.addEventListener('change', () => {
            try {
              const result = decode(input.value, rule); error.textContent = '';
              if (input.checkValidity && !input.checkValidity()) { input.reportValidity(); return; }
              write(draft => parameter(draft, selected, key, result));
            } catch (problem) { error.textContent = problem.message; }
          });
          field.append(input); if (rule.description) field.append(node('small', rule.description)); field.append(error); group.append(field);
        }
      }
      if (!!current.profile?.observation !== !!current.profile?.science) {
        const hint = node('p', 'Для полного научного расчёта выберите и генератор измерений, и обработчик.'); hint.className = 'muted'; host.append(hint);
      }
      if (focused) for (const input of host.querySelectorAll('[data-module-field]')) if (input.dataset.moduleField === focused) input.focus();
    }
    editor.addEventListener('input', refresh);
    return {refresh};
  }
  return {scene, choices, select, parameter, decode, settingsSchema, attach};
})();
