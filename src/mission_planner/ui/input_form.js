/* Общая форма обычного MSB-входа; физические поля приходят из каталога модулей. */
'use strict';
globalThis.InputFormEditor = (() => {
  const clone = value => value === undefined ? undefined : structuredClone(value);
  function initial(rule) {
    if (!rule || typeof rule !== 'object') return undefined;
    if (rule.default !== undefined) return clone(rule.default);
    if (rule.const !== undefined) return clone(rule.const);
    if (rule.type === 'array') return Array.from({length: rule.minItems || 0}, (_,i) => initial(rule.prefixItems?.[i] || rule.items) ?? null);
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
  function inputAdapters(item, catalogue) {
    return Object.entries(catalogue?.system_inputs || {}).filter(([name,adapter])=>item &&
      item.type===adapter.input_type && (!adapter.scenarios.length || adapter.scenarios.includes(item.scenario?.scenario)) &&
      (!adapter.formats.length || adapter.formats.includes(item.format_id)))
      .map(([name])=>({value:name,label:name}));
  }
  function projectInputs(project, catalogue) {
    return Object.values(project?.items || {}).filter(item=>inputAdapters(item,catalogue).length)
      .map(item=>({value:item.name,label:item.name}));
  }
  function adapterSelection(value,path,inputField,adapterField){
    const current=read(value,path.slice(0,-1)), siblings=read(value,path.slice(0,-2));
    const rows=Array.isArray(siblings)?siblings:[current];
    const selected=new Set(rows.filter(row=>row?.[inputField]===current?.[inputField])
      .map(row=>row?.[adapterField]).filter(item=>typeof item==='string'&&item));
    return {adapter:selected.size===1?[...selected][0]:undefined,conflict:selected.size>1};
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
    function merge(base,value){
      if(value===undefined)return clone(base);
      if(base && value && !Array.isArray(base)&&!Array.isArray(value)&&typeof base==='object'&&typeof value==='object')
        return Object.fromEntries([...new Set([...Object.keys(base),...Object.keys(value)])].map(key=>[key,merge(base[key],value[key])]));
      return clone(value);
    }
    const value = merge(initial(form.schema)||{},form.draft);
    value.provenance = {...value.provenance, input_form: id};
    return value;
  }
  function attach({host, editor, catalogue, canWrite, project = () => null, describeInput = null, changed = () => {}}) {
    const node = (tag, text) => { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; return el; };
    let stamp = '';
    const references = new Map();
    const inputReferences = new Map(), descriptions = new Map();
    let describedProject = null;
    function setOptions(input, options, saved, placeholder, error='', pending=false) {
      const empty=node('option',placeholder);empty.value='';input.replaceChildren(empty);
      for(const choice of options){const option=node('option',choice.label);option.value=JSON.stringify(choice.value);input.append(option);}
      const missing=!pending && saved!==undefined && !options.some(choice=>choice.value===saved);
      if(pending && saved!==undefined){const option=node('option',String(saved)+' · чтение…');option.value=JSON.stringify(saved);input.append(option);}
      if(missing){const option=node('option',String(saved)+' · недоступно');option.value=JSON.stringify(saved);option.disabled=true;input.append(option);}
      input.value=saved===undefined?'':JSON.stringify(saved);
      input.setCustomValidity(error || (missing?'Выберите существующий объект.':''));
    }
    function refreshInputReferences(value) {
      const context=project();
      if(context!==describedProject){descriptions.clear();describedProject=context;}
      for(const [input, record] of inputReferences){
        const {rule,path}=record, saved=read(value,path);
        if(rule['x-project-input']){
          setOptions(input,projectInputs(context,catalogue()),saved,'Выберите подготовленный вход');
          input.disabled=!canWrite();continue;
        }
        if(rule['x-input-adapters-from']){
          const name=read(value,[...path.slice(0,-1),rule['x-input-adapters-from']]);
          const options=inputAdapters(context?.items?.[name],catalogue());
          const selected=adapterSelection(value,path,rule['x-input-adapters-from'],path.at(-1));
          setOptions(input,options,saved,selected.adapter?'Общий выбор: '+selected.adapter:'Автоматически');input.disabled=!canWrite();
          if(input.parentElement)input.parentElement.hidden=saved===undefined&&!selected.conflict&&(options.length<=1||!!selected.adapter);
          continue;
        }
        const name=read(value,[...path.slice(0,-1),rule['x-input-objects-from']]);
        const selection=rule['x-input-adapter-from']?adapterSelection(value,path,rule['x-input-objects-from'],rule['x-input-adapter-from']):{};
        const adapter=selection.adapter;
        const key=JSON.stringify([name,adapter || null]);
        if(selection.conflict){setOptions(input,[],saved,'Несогласованный способ подключения','Для одного входа выберите один способ подключения.');input.dataset.bindingLoading='false';input.disabled=!canWrite();continue;}
        if(!name || !context?.items?.[name] || !describeInput){
          setOptions(input,[],saved,'Сначала выберите вход модели');input.disabled=!canWrite();
          input.dataset.bindingLoading='false';continue;
        }
        if(!descriptions.has(key)){
          const entry={pending:true};descriptions.set(key,entry);
          Promise.resolve().then(()=>describeInput(name,adapter)).then(result=>{entry.result=result;},problem=>{entry.error=problem.message;})
            .finally(()=>{
              entry.pending=false;
              if(project()!==context || host.hidden)return;
              try{refreshInputReferences(ConfigurationHelp.parseEditor(editor));}catch(_){/* Invalid draft stays in the editor. */}
            });
        }
        const entry=descriptions.get(key);
        input.dataset.bindingLoading=String(entry.pending);
        if(entry.pending){setOptions(input,[],saved,'Чтение объектов модели…','',true);input.disabled=true;continue;}
        const options=(entry.result?.objects || []).map(item=>({value:item.id,label:item.title+' · '+item.id}));
        setOptions(input,options,saved,entry.error?'Вход не описан':'Выберите объект модели',entry.error || '');
        input.disabled=!canWrite();
      }
    }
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
      if (!rule || typeof rule !== 'object') return;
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
        const fixed = rule.type === 'array' && Number.isInteger(rule.minItems) && rule.minItems>0 && rule.minItems===rule.maxItems;
        if (!required && (!mapping || value!==undefined)) {
          const actions=node('div');actions.className='button-row';
          const toggle=node('button',value===undefined ? 'Настроить: '+title.toLowerCase() : 'Не использовать: '+title.toLowerCase());
          toggle.type='button';toggle.disabled=!canWrite();toggle.dataset.inputOptional=JSON.stringify(path);
          toggle.addEventListener('click',()=>write(path,value===undefined?initial(rule):undefined,true));
          actions.append(toggle);group.append(actions);
          if(value===undefined){group.append(node('p','Не задано.'));return;}
        }
        if (fixed) {
          group.classList?.add('input-form-vector');
          for(let index=0;index<rule.minItems;index++){
            const child=rule.prefixItems?.[index] || rule.items;
            const label=rule.prefixItems?.[index]?.title || (child?.title || 'Компонента')+' '+(index+1);
            render({...child,title:label},value?.[index],[...path,index],group,true);
          }
          if(Array.isArray(value) && value.length>rule.maxItems){
            group.append(node('p','Ожидается '+rule.maxItems+' значений; сейчас '+value.length+'. Лишние значения сохраняются до исправления.'));
            const actions=node('div');actions.className='button-row';
            const trim=node('button','Удалить лишние значения');trim.type='button';trim.disabled=!canWrite();
            trim.addEventListener('click',()=>write(path,read(ConfigurationHelp.parseEditor(editor),path).slice(0,rule.maxItems),true));
            actions.append(trim);group.append(actions);
          }
          return;
        }
        if (rule.type === 'array' || mapping) {
          const values = value || (mapping ? {} : []), entries = Object.entries(values);
          for (const [key, entry] of entries) {
            const part = mapping ? key : Number(key), child = mapping ? rule.additionalProperties : rule.items;
            const row = node('div'); row.className = 'input-form-row'; group.append(row);
            if (mapping) {
              const label = node('label', rule['x-key-title'] || (rule['x-key-name']==='name'?'Имя наблюдения':'Идентификатор')), input = node('input'); input.value = key; input.required = true;
              input.dataset.inputKey = JSON.stringify([...path,key]);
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
              const prefix=rule['x-key-prefix'] || (rule['x-key-name']==='name'?'observation':'item');
              let index = 1; while (Object.hasOwn(current, prefix+'-' + index)) index++;
              const key = prefix+'-' + index;
              const next=rule['x-key-name']?{...entry,[rule['x-key-name']]:key}:entry ?? null;
              write(path, {...current, [key]: next}, true);
            } else write(path, [...current, entry ?? null], true);
          });
          actions.append(add); group.append(actions);
          if (!entries.length) group.append(node('p', 'Список пуст.'));
        } else {
          for (const [key, child] of Object.entries(rule.properties || {}))
            render(child, value?.[key], [...path, key], group, (rule.required || []).includes(key));
        }
        return;
      }
      const label = node('label', title + (rule['x-unit'] ? ', ' + rule['x-unit'] : '') + (required ? ' *' : ''));
      const select = rule.enum || rule.type === 'boolean' || rule['x-options-from'] || rule['x-project-input'] || rule['x-input-objects-from'] || rule['x-input-adapters-from'];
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
      if (rule['x-project-input'] || rule['x-input-objects-from'] || rule['x-input-adapters-from']) inputReferences.set(input, {rule,path});
    }
    function refresh() {
      let value;
      try { value = ConfigurationHelp.parseEditor(editor); } catch (_) { host.hidden = true; stamp = ''; return; }
      const form = catalogue()?.input_forms?.[value?.provenance?.input_form];
      host.hidden = !form;
      if (!form) { stamp = ''; return; }
      const nextStamp=JSON.stringify([editor.value, canWrite()]);
      if (stamp === nextStamp) { refreshReferences(value); refreshInputReferences(value); return; }
      stamp = nextStamp;
      references.clear();
      inputReferences.clear();
      host.replaceChildren(node('h3', form.title));
      if (form.schema.description) host.append(node('p', form.schema.description));
      host.append(node('p', 'Заполните физические входы. Обязательные поля отмечены *. Сохранение создаёт новую версию; расчёт запускается отдельно.'));
      render(form.schema, value, [], host);
      refreshReferences(value);
      refreshInputReferences(value);
    }
    function validate() {
      if (host.hidden) return;
      if(host.querySelector('[data-binding-loading="true"]'))throw new Error('Дождитесь чтения объектов модели.');
      for (const input of host.querySelectorAll('input, select')) {
        if (!input.reportValidity()) throw new Error('Заполните обязательные поля и исправьте отмеченные значения.');
      }
    }
    editor.addEventListener('input', refresh);
    return {refresh, validate};
  }
  return {initial, read, replace, choices, projectInputs, inputAdapters, adapterSelection, draft, attach};
})();
