/* Общая форма обычного MSB-входа; физические поля приходят из каталога модулей. */
'use strict';
globalThis.InputFormEditor = (() => {
  const clone = value => value === undefined ? undefined : structuredClone(value);
  function initial(rule) {
    if (rule.default !== undefined) return clone(rule.default);
    if (rule.const !== undefined) return clone(rule.const);
    if (rule.type === 'array') return Array.from({length: rule.minItems || 0}, () => initial(rule.items) ?? null);
    if (rule.type === 'object') {
      const result = {};
      for (const [key, child] of Object.entries(rule.properties || {})) {
        if (!(rule.required || []).includes(key) && child.default === undefined && child.const === undefined) continue;
        const value = initial(child); if (value !== undefined) result[key] = value;
      }
      return result;
    }
    return undefined;
  }
  function read(value, path) { return path.reduce((current, key) => current && Object.hasOwn(current, key) ? current[key] : undefined, value); }
  function choices(value, rule) {
    const source=rule['x-options-from'], rows=source ? read(value, source.path) : null;
    return Array.isArray(rows) ? rows.filter(row=>typeof row?.[source.value]==='string' && row[source.value].trim())
      .map(row=>({value:row[source.value], label:source.label && row[source.label]
        ? row[source.label]+' · '+row[source.value] : row[source.value]})) : [];
  }
  function replace(value, path, next) {
    if (!path.length || path.some(part => ['__proto__','constructor','prototype'].includes(part)))
      throw new Error('Недопустимый путь поля.');
    const result = clone(value); let current = result;
    for (let i = 0; i < path.length - 1; i++) {
      const key = path[i];
      if (current[key] === undefined || current[key] === null) current[key] = typeof path[i + 1] === 'number' ? [] : {};
      current = current[key];
    }
    if (next === undefined) delete current[path.at(-1)]; else current[path.at(-1)] = next;
    return result;
  }
  function draft(form, id) {
    const value = clone(form.draft);
    value.provenance = {...value.provenance, input_form: id};
    return value;
  }
  function attach({host, editor, catalogue, canWrite, changed = () => {}}) {
    const node = (tag, text) => { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; return el; };
    let stamp = '';
    const references = new Map();
    function refreshReferences(value) {
      for (const [input, {rule,path}] of references) {
        const saved=read(value,path), options=choices(value,rule), empty=node('option','Выберите объект');
        empty.value=''; input.replaceChildren(empty);
        for(const choice of options){const option=node('option',choice.label);option.value=JSON.stringify(choice.value);input.append(option);}
        const missing=saved!==undefined && !options.some(choice=>choice.value===saved);
        if(missing){const option=node('option',String(saved)+' · объекта нет в каталоге');option.value=JSON.stringify(saved);option.disabled=true;input.append(option);}
        input.value=saved===undefined?'':JSON.stringify(saved);
        input.setCustomValidity(missing?'Выберите существующий объект из каталога.':'');
      }
    }
    function write(path, next, redraw = false) {
      if (!canWrite()) return;
      const value = ConfigurationHelp.parseEditor(editor);
      editor.value = JSON.stringify(replace(value, path, next), null, 2);
      stamp = redraw ? '' : JSON.stringify([editor.value, canWrite()]);
      editor.dispatchEvent(new Event('input', {bubbles: true}));
      changed();
    }
    function render(rule, value, path, parent, required = false) {
      if (rule['x-hidden']) return;
      if (!path.length && rule.type === 'object') {
        for (const [key, child] of Object.entries(rule.properties || {}))
          render(child, value?.[key], [key], parent, (rule.required || []).includes(key));
        return;
      }
      const title = rule.title || String(path.at(-1) || 'Задача');
      if (rule.type === 'object' || rule.type === 'array') {
        const group = node('fieldset'), legend = node('legend', title);
        group.dataset.inputContainer = JSON.stringify(path);
        group.className = 'input-form-group'; group.append(legend); parent.append(group);
        if (rule.description) group.append(node('p', rule.description));
        const mapping = rule.type === 'object' && !rule.properties && typeof rule.additionalProperties === 'object';
        if (rule.type === 'array' || mapping) {
          const values = value || (mapping ? {} : []), entries = Object.entries(values);
          for (const [key, entry] of entries) {
            const part = mapping ? key : Number(key), child = mapping ? rule.additionalProperties : rule.items;
            const row = node('div'); row.className = 'input-form-row'; group.append(row);
            if (mapping) {
              const label = node('label', 'Имя наблюдения'), input = node('input'); input.value = key; input.required = true;
              input.disabled = !canWrite(); label.append(input); row.append(label);
              input.addEventListener('change', () => {
                const name = input.value.trim(), latest = read(ConfigurationHelp.parseEditor(editor), path) || {};
                if (!name || (name !== key && Object.hasOwn(latest, name)) || ['__proto__','constructor','prototype'].includes(name)) {
                  input.setCustomValidity('Нужно уникальное непустое имя.'); input.reportValidity(); return;
                }
                input.setCustomValidity('');
                const updated = Object.fromEntries(Object.entries(latest).map(([old, item]) => old === key
                  ? [name, rule['x-key-name'] ? {...item, [rule['x-key-name']]: name} : item] : [old, item]));
                write(path, updated, true);
              });
            }
            render(child, entry, [...path, part], row, true);
            const actions = node('div'); actions.className = 'button-row';
            const remove = node('button', 'Удалить элемент'); remove.type = 'button'; remove.disabled = !canWrite();
            remove.addEventListener('click', () => {
              const current = read(ConfigurationHelp.parseEditor(editor), path);
              if (mapping) { const next = {...current}; delete next[key]; write(path, next, true); }
              else write(path, current.filter((_, index) => index !== part), true);
            });
            actions.append(remove); row.append(actions);
          }
          const actions = node('div'); actions.className = 'button-row';
          const add = node('button', 'Добавить: ' + title.toLowerCase()); add.type = 'button';
          add.dataset.inputAdd = JSON.stringify(path);
          add.disabled = !canWrite() || (!mapping && rule.maxItems !== undefined && entries.length >= rule.maxItems);
          add.addEventListener('click', () => {
            const current = read(ConfigurationHelp.parseEditor(editor), path) || (mapping ? {} : []);
            const entry = initial(mapping ? rule.additionalProperties : rule.items);
            if (mapping) {
              let index = 1; while (Object.hasOwn(current, 'observation-' + index)) index++;
              const key = 'observation-' + index;
              write(path, {...current, [key]: {...entry, ...(rule['x-key-name'] ? {[rule['x-key-name']]: key} : {})}}, true);
            } else write(path, [...current, entry ?? null], true);
          });
          actions.append(add); group.append(actions);
          if (!entries.length) group.append(node('p', 'Элементы ещё не заданы.'));
        } else {
          for (const [key, child] of Object.entries(rule.properties || {}))
            render(child, value?.[key], [...path, key], group, (rule.required || []).includes(key));
        }
        return;
      }
      const label = node('label', title + (rule['x-unit'] ? ', ' + rule['x-unit'] : '') + (required ? ' *' : ''));
      const select = rule.enum || rule.type === 'boolean' || rule['x-options-from'];
      const input = node(select ? 'select' : 'input'); input.disabled = !canWrite(); input.required = required;
      input.dataset.inputPath = JSON.stringify(path);
      if (select) {
        const empty = node('option', 'Укажите значение'); empty.value = ''; input.append(empty);
        for (const item of rule.enum || (rule.type==='boolean' ? [true, false] : [])) {
          const option = node('option', rule['x-enum-labels']?.[item] || (item === true ? 'Да' : item === false ? 'Нет' : String(item)));
          option.value = JSON.stringify(item); input.append(option);
        }
        input.value = value === undefined || value === null ? '' : JSON.stringify(value);
      } else {
        input.type = ['number','integer'].includes(rule.type) ? 'number' : 'text';
        input.value = value === undefined || value === null ? '' : String(value);
        if (input.type === 'number') {
          input.step = rule.type === 'integer' ? '1' : 'any';
          if (rule.minimum !== undefined) input.min = rule.minimum;
          if (rule.maximum !== undefined) input.max = rule.maximum;
        }
      }
      input.addEventListener('input', () => {
        input.setCustomValidity('');
        let next;
        if (input.value !== '') {
          next = select ? JSON.parse(input.value) : input.type === 'number' ? Number(input.value) : input.value;
          if (input.type === 'number' && (!Number.isFinite(next) || (rule.type === 'integer' && !Number.isInteger(next)) ||
              (rule.exclusiveMinimum !== undefined && next <= rule.exclusiveMinimum))) {
            input.setCustomValidity('Проверьте допустимое числовое значение.'); return;
          }
        }
        write(path, next);
      });
      label.append(input); if (rule.description) label.append(node('small', rule.description)); parent.append(label);
      if (rule['x-options-from']) references.set(input, {rule,path});
    }
    function refresh() {
      let value;
      try { value = ConfigurationHelp.parseEditor(editor); } catch (_) { host.hidden = true; stamp = ''; return; }
      const form = catalogue()?.input_forms?.[value?.provenance?.input_form];
      host.hidden = !form;
      if (!form) { stamp = ''; return; }
      const nextStamp=JSON.stringify([editor.value, canWrite()]);
      if (stamp === nextStamp) { refreshReferences(value); return; }
      stamp = nextStamp;
      references.clear();
      host.replaceChildren(node('h3', form.title));
      if (form.schema.description) host.append(node('p', form.schema.description));
      host.append(node('p', 'Заполните физические входы. Обязательные поля отмечены *. Сохранение создаёт новую версию; расчёт запускается отдельно.'));
      render(form.schema, value, [], host);
      refreshReferences(value);
    }
    function validate() {
      if (host.hidden) return;
      for (const input of host.querySelectorAll('input, select')) {
        if (!input.reportValidity()) throw new Error('Заполните обязательные поля и исправьте отмеченные значения.');
      }
    }
    editor.addEventListener('input', refresh);
    return {refresh, validate};
  }
  return {initial, read, replace, choices, draft, attach};
})();
