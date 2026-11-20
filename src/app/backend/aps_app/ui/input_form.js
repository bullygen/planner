/* Общая форма обычного MSB-входа; физические поля приходят из каталога модулей. */
'use strict';
globalThis.InputFormEditor = (() => {
  const clone = value => value === undefined ? undefined : structuredClone(value);
  const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  function variantSchema(rule,value) {
    const key=rule?.['x-discriminator'];if(!key || rule._resolvedVariant)return rule;
    const selected=value?.[key] ?? rule.properties?.[key]?.default;
    const branch=rule.oneOf?.find(item=>item.properties?.[key]?.const===selected);
    if(!branch)return rule;
    const properties={...rule.properties,...branch.properties};properties[key]=rule.properties[key];
    return {...rule,_resolvedVariant:true,_excludedProperties:Object.keys(properties).filter(key=>properties[key]===false),
      properties:Object.fromEntries(Object.entries(properties).filter(([,child])=>child!==false)),
      required:[...new Set([...(rule.required || []),...(branch.required || [])])]};
  }
  function initial(rule) {
    if (!rule || typeof rule !== 'object') return undefined;
    rule=variantSchema(rule,{});
    if (rule.default !== undefined) return clone(rule.default);
    if (rule.const !== undefined) return clone(rule.const);
    if (rule.type === 'array') return Array.from({length: rule.minItems || 0}, (_,i) =>
      initial(rule.prefixItems?.[i] || (Array.isArray(rule.items) ? rule.items[i] || rule.additionalItems : rule.items)) ?? null);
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
  function switchVariant(rule, value, key, next) {
    function conform(schema,current) {
      if(!schema || typeof schema!=='object')return clone(current);
      const shape=variantSchema(schema,current);
      if(shape.type==='object' && current && typeof current==='object' && !Array.isArray(current)){
        const supplied={...initial(shape),...current}, result={};
        for(const [name,item] of Object.entries(supplied)){
          const child=shape.properties?.[name];
          if(shape._excludedProperties?.includes(name) || child===false || child===undefined && shape.additionalProperties===false)continue;
          result[name]=conform(child || shape.additionalProperties,item);
        }
        return result;
      }
      if(shape.type==='array' && Array.isArray(current))return current.map((item,index)=>conform(shape.prefixItems?.[index] || shape.items,item));
      return clone(current);
    }
    return conform(rule,{...value,[key]:next});
  }
  function read(value, path) { return path.reduce((current, key) => current && Object.hasOwn(current, key) ? current[key] : undefined, value); }
  function choices(value, rule) {
    const source=rule['x-options-from'], rows=source
      ? (source.paths || [source.path]).flatMap(path=>{const rows=read(value,path);return Array.isArray(rows)?rows:[];}) : null;
    return Array.isArray(rows) ? [...new Map(rows.filter(row=>typeof row?.[source.value]==='string' && row[source.value].trim()
      && (!source.where || Array.isArray(row[source.where.field]) && row[source.where.field].includes(source.where.contains)))
      .map(row=>({value:row[source.value], label:source.label && row[source.label]
        ? row[source.label]+' · '+row[source.value] : row[source.value]})).map(row=>[row.value,row])).values()] : [];
  }
  function parameterChoices(value,path,rule,project,catalogue) {
    const spec=rule['x-parameter-path'], target=read(value,path.slice(0,-1)), name=target?.[spec.input_field];
    const root=name?project?.items?.[name]:read(value,spec.system_path), policy=spec.policy;
    if(!root)return {options:[],error:'Сначала выберите существующий вход.'};
    const form=name ? catalogue?.input_forms?.[root.provenance?.input_form] || Object.values(catalogue?.input_forms || {}).find(form=>
      form.draft?.type===root.type && (root.scenario?.scenario?form.draft?.scenario?.scenario===root.scenario.scenario:form.draft?.format_id===root.format_id))
      : catalogue?.input_forms?.[value.provenance?.input_form];
    const schema=name ? form?.schema || (root.data_schema?{properties:{data:root.data_schema}}:{})
      : read(form?.schema,spec.system_path.flatMap(key=>['properties',key])) || {};
    const prefixes=name?policy.input_prefixes:policy.system_prefixes, options=[];
    const profile=read(root,policy.profile_path) || {}, modules=policy.module_roles.map(role=>profile[role]).filter(Boolean);
    let visited=0,truncated=false;
    function visit(item,keys,definition,labels) {
      if(++visited>20000){truncated=true;return;}
      if(keys.some(key=>policy.protected.includes(key)))return;
      const moduleIndex=keys.indexOf(policy.module_field);
      if(moduleIndex>=0 && keys.length>moduleIndex+1 && !modules.includes(keys[moduleIndex+1]))return;
      if(typeof item==='boolean' || typeof item==='number' && Number.isFinite(item)){
        if(!prefixes.some(prefix=>same(keys.slice(0,prefix.length),prefix)))return;
        const unit=definition?.['x-unit'], current=typeof item==='boolean'?(item?'Да':'Нет'):String(item);
        options.push({value:keys,label:labels.join(' · ')+' = '+current+(unit?' '+unit:''),unit,current:item});return;
      }
      if(!item || typeof item!=='object')return;
      for(const [key,child] of Object.entries(item)){
        if(truncated)break;
        const part=Array.isArray(item)?Number(key):key, next=[...keys,part];
        if(!prefixes.some(prefix=>same(next.slice(0,prefix.length),prefix)||same(prefix.slice(0,next.length),next)))continue;
        const childRule=Array.isArray(item)?definition?.prefixItems?.[part] || definition?.items
          : definition?.properties?.[key] || definition?.additionalProperties;
        const title=Array.isArray(item)?child?.title || child?.name || child?.id || child?.[definition?.['x-unique-key']] || String(part+1):childRule?.title || key;
        visit(child,next,childRule,[...labels,title]);
      }
    }
    visit(root,[],schema,[]);
    return {options,truncated,error:''};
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
  function projectEntities(project, types) {
    return Object.values(project?.items || {}).filter(item=>types.includes(item.type))
      .map(item=>({value:item.name,label:item.name}));
  }
  function engineChoices(catalogue, kind) {
    return (catalogue?.engines || []).filter(engine=>engine.kind===kind).map(engine=>({value:engine.plugin_id,
      label:engine.capabilities?.title || engine.capabilities?.description?.split('\n')[0] || engine.name || engine.plugin_id}));
  }
  function adapterSelection(value,path,inputField,adapterField){
    const current=read(value,path.slice(0,-1)), siblings=read(value,path.slice(0,-2));
    const rows=Array.isArray(siblings)?siblings:[current];
    const selected=new Set(rows.filter(row=>row?.[inputField]===current?.[inputField])
      .map(row=>row?.[adapterField]).filter(item=>typeof item==='string'&&item));
    return {adapter:selected.size===1?[...selected][0]:undefined,conflict:selected.size>1};
  }
  function stateChoices(value,path,rule,project,description) {
    const spec=rule['x-state-choice'], owner=read(value,path.slice(0,-spec.owner_up)) || {};
    const bindings=read(value,spec.bindings_path) || [], components=read(value,spec.components_path) || [];
    const selected=owner[spec.component_field], sources=[];let pending=false,error='';
    for(const binding of bindings){
      if(spec.kind!=='component' && binding.component_id!==selected)continue;
      const name=binding.input_ref;if(!project?.items?.[name])continue;
      const adapters=[...new Set(bindings.filter(row=>row.input_ref===name).map(row=>row.adapter).filter(Boolean))];
      if(adapters.length>1){error='Для одного входа выберите один способ подключения.';continue;}
      const entry=description(name,adapters[0]);pending ||= !!entry?.pending;
      if(entry?.error){error=entry.error;continue;}
      const object=entry?.result?.objects?.find(item=>item.id===binding.object_id);
      if(object && Object.keys(object.state_sources || {}).length)sources.push({component:binding.component_id,object});
    }
    if(spec.kind==='component')return {pending,error,options:[...new Map(sources.map(item=>{
      const component=components.find(row=>row.id===item.component);return [item.component,{value:item.component,label:component?.title || item.component}];})).values()]};
    if(!selected)return {pending:false,error:'',options:[]};
    if(!pending && sources.length!==1)return {pending,error:error || 'Нужен один исполнитель с объявленными состояниями этого объекта.',options:[]};
    if(!sources.length)return {pending,error,options:[]};
    const declared=sources[0].object.state_sources;
    if(spec.kind==='source')return {pending,error,options:Object.entries(declared).map(([value,item])=>({value,label:item.title,hint:item.sampling}))};
    const source=declared[owner[spec.source_field]];
    return {pending,error,options:Object.entries(source?.fields || {}).map(([value,item])=>({value,label:item.title+', '+item.unit,unit:item.unit}))};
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
  function operationForm(catalogue, id, subject) {
    const descriptor=catalogue?.public_operations?.[id];
    if(!descriptor)return null;
    function fields(rule) {
      if(!rule || typeof rule!=='object')return {'x-json':true};
      const copy={...rule};
      if(Array.isArray(rule.type) || rule.type==='object' && !rule.properties || rule.type==='array' && !rule.items
          || !rule.type && !rule.enum && rule.const===undefined)copy['x-json']=true;
      if(rule.properties)copy.properties=Object.fromEntries(Object.entries(rule.properties).map(([key,value])=>[key,fields(value)]));
      if(rule.items)copy.items=fields(rule.items);
      return copy;
    }
    const schema=descriptor.parameter_variants?.[subject?.type] || descriptor.parameters_schema;
    return {title:descriptor.description?.split('\n')[0] || id,schema:fields(schema)};
  }
  function attach({host, editor, catalogue, canWrite, project = () => null, describeInput = null, changed = () => {}, formProvider = null,
                   notice = 'Обязательные поля отмечены *. Сохранение создаёт новую версию; расчёт запускается отдельно.'}) {
    const node = (tag, text) => { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; return el; };
    let stamp = '';
    const references = new Map();
    const parameterReferences=new Map();
    const inputReferences = new Map(), descriptions = new Map();
    let describedProject = null;
    function descriptionEntry(name,adapter,context) {
      const key=JSON.stringify([name,adapter || null]);
      if(!describeInput)return {error:'Описание модели недоступно.'};
      if(!descriptions.has(key)){
        const entry={pending:true};descriptions.set(key,entry);
        Promise.resolve().then(()=>describeInput(name,adapter)).then(result=>{entry.result=result;},problem=>{entry.error=problem.message;})
          .finally(()=>{
            entry.pending=false;
            if(project()!==context || host.hidden)return;
            try{refreshInputReferences(ConfigurationHelp.parseEditor(editor));}catch(_){/* Invalid draft stays in the editor. */}
          });
      }
      return descriptions.get(key);
    }
    function setOptions(input, options, saved, placeholder, error='', pending=false) {
      const empty=node('option',placeholder);empty.value='';input.replaceChildren(empty);
      for(const choice of options){const option=node('option',choice.label);option.value=JSON.stringify(choice.value);input.append(option);}
      const missing=!pending && saved!==undefined && !options.some(choice=>same(choice.value,saved));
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
        if(rule['x-engine-kind']){
          setOptions(input,engineChoices(catalogue(),rule['x-engine-kind']),saved,'Выберите установленный модуль');
          input.disabled=!canWrite();continue;
        }
        if(rule['x-project-types']){
          setOptions(input,projectEntities(context,rule['x-project-types']),saved,rule['x-empty-label'] || 'Выберите объект');
          input.disabled=!canWrite();continue;
        }
        if(rule['x-state-choice']){
          const offered=stateChoices(value,path,rule,context,(name,adapter)=>descriptionEntry(name,adapter,context));
          setOptions(input,offered.options,saved,'Выберите '+({component:'объект',source:'источник',field:'поле'}[rule['x-state-choice'].kind]),offered.error,offered.pending);
          input.dataset.bindingLoading=String(offered.pending);input.disabled=!canWrite()||offered.pending;
          if(record.hint)record.hint.textContent=offered.options.find(item=>same(item.value,saved))?.hint || '';
          continue;
        }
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
        if(selection.conflict){setOptions(input,[],saved,'Несогласованный способ подключения','Для одного входа выберите один способ подключения.');input.dataset.bindingLoading='false';input.disabled=!canWrite();continue;}
        if(!name || !context?.items?.[name] || !describeInput){
          setOptions(input,[],saved,'Сначала выберите вход модели');input.disabled=!canWrite();
          input.dataset.bindingLoading='false';continue;
        }
        const entry=descriptionEntry(name,adapter,context);
        input.dataset.bindingLoading=String(entry.pending);
        if(entry.pending){setOptions(input,[],saved,'Чтение объектов модели…','',true);input.disabled=true;continue;}
        const options=(entry.result?.objects || []).map(item=>({value:item.id,label:item.title+' · '+item.id}));
        setOptions(input,options,saved,entry.error?'Вход не описан':'Выберите объект модели',entry.error || '');
        input.disabled=!canWrite();
      }
    }
    function refreshReferences(value) {
      for (const [input, {rule,path}] of references) {
        const saved=read(value,path), options=choices(value,rule), empty=node('option',rule['x-empty-label'] || 'Выберите объект');
        empty.value=''; input.replaceChildren(empty);
        for(const choice of options){const option=node('option',choice.label);option.value=JSON.stringify(choice.value);input.append(option);}
        const missing=saved!==undefined && !options.some(choice=>choice.value===saved);
        if(missing){const option=node('option',String(saved)+' · объекта нет в каталоге');option.value=JSON.stringify(saved);option.disabled=true;input.append(option);}
        input.value=saved===undefined?'':JSON.stringify(saved);
        input.setCustomValidity(missing?'Выберите существующий объект из каталога.':'');
      }
      for(const [input,{rule,path,hint}] of parameterReferences){
        const found=parameterChoices(value,path,rule,project(),catalogue()), saved=read(value,path);
        setOptions(input,found.options,saved,'Выберите параметр',found.error);
        const selected=found.options.find(item=>same(item.value,saved));
        input.title=selected?.label || '';
        const shown=typeof selected?.current==='boolean'?(selected.current?'Да':'Нет'):String(selected?.current);
        hint.textContent=selected ? 'Сейчас: '+shown+(selected.unit?' '+selected.unit+'. Границы и шаг — в тех же единицах.':'. Единица в описании поля не объявлена; используйте единицы исходного входа.') : '';
        if(found.truncated)hint.textContent+=' Список ограничен первыми 20 000 полями входа.';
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
      if(rule?.['x-json']) {
        const label=node('label',(rule.title || String(path.at(-1) || 'Параметры'))+(required?' *':'')), input=node('textarea');
        input.dataset.inputPath=JSON.stringify(path);input.required=required;input.disabled=!canWrite();
        input.value=value===undefined?'':JSON.stringify(value,null,2);
        input.addEventListener('change',()=>{
          try{const parsed=input.value.trim()?JSON.parse(input.value):undefined;
            if(required && parsed===undefined)throw new Error('Заполните обязательное поле.');
            input.setCustomValidity('');write(path,parsed,true);
          }catch(error){input.setCustomValidity('Проверьте JSON: '+error.message);input.reportValidity();}
        });
        label.append(input);if(rule.description)label.append(node('small',rule.description));parent.append(label);return;
      }
      if (!rule || typeof rule !== 'object') return;
      if (rule['x-hidden']) return;
      const variant=rule['x-discriminator']?rule:null;
      rule=variantSchema(rule,value);
      const moduleRule=rule['x-module-settings']?rule:null;
      if(rule['x-module-settings'] && globalThis.ModuleSelector)rule=ModuleSelector.settingsSchema(rule,value,catalogue());
      if (!path.length && rule.type === 'object') {
        for (const [key, child] of Object.entries(rule.properties || {}))
          render(child, value?.[key], [key], parent, (rule.required || []).includes(key));
        return;
      }
      const title = rule.title || String(path.at(-1) || 'Задача');
      if(rule['x-parameter-path']){
        const label=node('label',title+(required?' *':'')), input=node('select'),hint=node('small');
        input.dataset.inputPath=JSON.stringify(path);input.required=required;input.disabled=!canWrite();
        input.addEventListener('input',()=>write(path,input.value?JSON.parse(input.value):undefined));
        label.append(input,hint);parent.append(label);parameterReferences.set(input,{rule,path,hint});return;
      }
      if (rule.type === 'object' || rule.type === 'array') {
        const group = node('fieldset'), legend = node('legend', title);
        group.dataset.inputContainer = JSON.stringify(path);
        group.className = 'input-form-group'+(rule['x-inline']?' input-form-inline':'');
        if(rule['x-inline'])legend.hidden=true;
        if(Object.values(rule.properties || {}).some(child=>child?.['x-parameter-path']))group.classList.add('input-form-parameter-target');
        group.append(legend); parent.append(group);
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
            actions.hidden=!!rule['x-keep-minimum'] && entries.length<=(rule.minItems || 0);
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
              const separator=rule['x-key-separator'] || '-';
              let index = 1; while (Object.hasOwn(current, prefix+separator + index)) index++;
              const key = prefix+separator + index;
              const next=rule['x-key-name']?{...entry,[rule['x-key-name']]:key}:entry ?? null;
              write(path, {...current, [key]: next}, true);
            } else write(path, [...current, entry ?? null], true);
          });
          actions.append(add); group.append(actions);
          if (!entries.length) group.append(node('p', 'Список пуст.'));
        } else {
          for (const [key, child] of Object.entries(rule.properties || {})){
            const module=rule['x-module-settings'];
            render({...child,...(variant && key===variant['x-discriminator']?{_variantParent:variant}:{}),
              ...(module && [module.engine,module.mode].includes(key)?{_moduleParent:moduleRule}:{})},
              value?.[key], [...path, key], group, (rule.required || []).includes(key));
          }
        }
        return;
      }
      const label = node('label', title + (rule['x-unit'] ? ', ' + rule['x-unit'] : '') + (required ? ' *' : ''));
      if(value===undefined && rule.default!==undefined)value=clone(rule.default);
      const select = rule.enum || rule.type === 'boolean' || rule['x-options-from'] || rule['x-project-input'] || rule['x-project-types'] || rule['x-engine-kind'] || rule['x-input-objects-from'] || rule['x-input-adapters-from'] || rule['x-state-choice'];
      const input = node(select ? 'select' : 'input'); input.disabled = !canWrite(); input.required = required;
      input.dataset.inputPath = JSON.stringify(path);
      if (select) {
        const empty = node('option', 'Укажите значение'); empty.value = ''; input.append(empty);
        for (const item of rule.enum || (rule.type==='boolean' ? [true, false] : [])) {
          const option = node('option', rule['x-enum-labels']?.[item] || (item === true ? 'Да' : item === false ? 'Нет' : String(item)));
          option.value = JSON.stringify(item); input.append(option);
        }
        if(rule.enum && value!==undefined && !rule.enum.some(item=>same(item,value))){
          const unavailable=node('option',String(value)+' · недоступно');unavailable.value=JSON.stringify(value);
          unavailable.disabled=true;input.append(unavailable);input.setCustomValidity('Выберите доступное значение.');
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
              (rule.exclusiveMinimum !== undefined && next <= rule.exclusiveMinimum) ||
              (rule.exclusiveMaximum !== undefined && next >= rule.exclusiveMaximum))) {
            input.setCustomValidity('Проверьте допустимое числовое значение.'); return;
          }
        }
        if(rule['x-state-choice']){
          const spec=rule['x-state-choice'], original=ConfigurationHelp.parseEditor(editor);
          let updated=replace(original,path,next), ownerPath=path.slice(0,-spec.owner_up);
          if(spec.kind==='component'){
            const sourcePath=[...ownerPath,spec.source_field], sourceRule={'x-state-choice':{...spec,kind:'source',owner_up:1}};
            const options=stateChoices(updated,sourcePath,sourceRule,project(),(name,adapter)=>descriptionEntry(name,adapter,project())).options;
            if(!options.some(item=>same(item.value,read(updated,sourcePath))))updated=replace(updated,sourcePath,options.length===1?options[0].value:undefined);
          }
          if(spec.kind==='field' && (spec.unit_field || spec.unit_map)){
            const options=stateChoices(updated,path,rule,project(),(name,adapter)=>descriptionEntry(name,adapter,project())).options;
            const unitPath=spec.unit_map?[...ownerPath,...spec.unit_map,path.at(-1)]:[...path.slice(0,-1),spec.unit_field];
            updated=replace(updated,unitPath,options.find(item=>same(item.value,next))?.unit);
          }
          write(ownerPath,read(updated,ownerPath),true);
        }else if(rule._variantParent){
          const latest=read(ConfigurationHelp.parseEditor(editor),path.slice(0,-1)) || {};
          write(path.slice(0,-1),switchVariant(rule._variantParent,latest,path.at(-1),next),true);
        }else if(rule._moduleParent){
          const latest=read(ConfigurationHelp.parseEditor(editor),path.slice(0,-1)) || {};
          const selected={...latest,[path.at(-1)]:next}, spec=rule._moduleParent['x-module-settings'];
          const shape=ModuleSelector.settingsSchema(rule._moduleParent,selected,catalogue());
          selected[spec.parameters]=initial(shape.properties[spec.parameters]);
          write(path.slice(0,-1),selected,true);
        }else write(path, next);
      });
      label.append(input); if (rule.description) label.append(node('small', rule.description)); parent.append(label);
      if (rule['x-options-from']) references.set(input, {rule,path});
      if (rule['x-project-input'] || rule['x-project-types'] || rule['x-engine-kind'] || rule['x-input-objects-from'] || rule['x-input-adapters-from'] || rule['x-state-choice']) {
        const hint=rule['x-state-choice']?node('small'):null;if(hint)label.append(hint);
        inputReferences.set(input, {rule,path,hint});
      }
    }
    function refresh() {
      let value;
      try { value = ConfigurationHelp.parseEditor(editor); } catch (_) { host.hidden = true; stamp = ''; return; }
      const form = formProvider ? formProvider(value) : catalogue()?.input_forms?.[value?.provenance?.input_form];
      host.hidden = !form;
      if (!form) { stamp = ''; return; }
      const nextStamp=JSON.stringify([editor.value, canWrite(), form.title, form.schema]);
      if (stamp === nextStamp) { refreshReferences(value); refreshInputReferences(value); return; }
      stamp = nextStamp;
      references.clear();
      parameterReferences.clear();
      inputReferences.clear();
      host.replaceChildren(node('h3', form.title));
      if (form.schema.description) host.append(node('p', form.schema.description));
      host.append(node('p', notice));
      render(form.schema, value, [], host);
      refreshReferences(value);
      refreshInputReferences(value);
    }
    function validate() {
      if (host.hidden) return;
      if(host.querySelector('[data-binding-loading="true"]'))throw new Error('Дождитесь чтения объектов модели.');
      for (const input of host.querySelectorAll('input, select, textarea')) {
        if (!input.reportValidity()) throw new Error('Заполните обязательные поля и исправьте отмеченные значения.');
      }
    }
    editor.addEventListener('input', refresh);
    return {refresh, validate};
  }
  return {initial, read, replace, choices, parameterChoices, stateChoices, variantSchema, switchVariant, projectInputs, projectEntities, engineChoices, inputAdapters, adapterSelection, draft, operationForm, attach};
})();
