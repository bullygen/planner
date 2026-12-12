import {readableName, technicalField} from './presentation.ts';
import { useEffect, useRef, useState } from 'react';
import { useQueries } from '@tanstack/react-query';
import { getDefaultRegistry } from '@rjsf/core';
import type { FieldProps } from '@rjsf/utils';
import { ADDITIONAL_PROPERTY_FLAG } from '@rjsf/utils';
import ContractForm from './contract-forms.tsx';
import type { FormDescriptor } from './contract-forms.tsx';
import { branchUrl, request } from './api.ts';
import { inputContract as helper, moduleContract } from './input-contracts.ts';
import TwinConnectionHelp from './twin-connection-view.tsx';
import type { Choice, Choices, Description, Entry, FormCatalogue, FormProject, Path } from './input-contracts.ts';

export type DomainContext = { projectId: string; branchId: string; revision: string; project: FormProject;
  readPaths: string[]; capabilities?: string[]; protected?: boolean; catalogue: FormCatalogue; forms: Record<string, FormDescriptor> };
export type FieldContext = Partial<DomainContext> & { rootData: any; rootPath?: Path; readOnlyFields?: string[]; updateRoot: (data: any) => void };
const native = getDefaultRegistry().fields;
const roles = [['outer', 'L1. Оптимизация'], ['scheduler', 'L2. Расписание'], ['twin', 'L3. Двойник'],
  ['observation', 'L4. Измерения'], ['science', 'L4. Обработка'], ['training', 'L5. Обучение']];
const choiceKeys = ['x-options-from', 'x-project-types', 'x-project-input', 'x-engine-kind',
  'x-input-objects-from', 'x-input-adapters-from', 'x-state-choice', 'x-parameter-path'];
const keyOf = (name: string, adapter?: string) => JSON.stringify([name, adapter ?? null]);

function DeclaredObjectField(props: FieldProps) {
  const properties = Object.fromEntries(Object.entries(props.schema.properties ?? {}).filter(([key, child]) =>
    !technicalField(key) && (typeof child !== 'object' || !(child as any)[ADDITIONAL_PROPERTY_FLAG])));
  // Extra MSB metadata remains in formData/JSON. Only declared fields belong in
  // the subject form; schema/ledger objects are not inferred editable controls.
  return <native.ObjectField {...props} schema={{ ...props.schema, properties, additionalProperties: false }} />;
}
const canDescribe = (context: FieldContext, name: string) => {
  if (typeof name !== 'string' || !name) return false;
  const path = '/items/' + name.replace(/~/g, '~0').replace(/\//g, '~1');
  return context.readPaths?.some(scope => !scope || path === scope || path.startsWith(scope + '/')) ?? false;
};

function descriptionRequests(root: any, path: Path, schema: any): { name: string; adapter?: string }[] {
  if (schema['x-input-objects-from']) {
    const name = helper.read(root, [...path.slice(0, -1), schema['x-input-objects-from']]);
    const selected = schema['x-input-adapter-from'] ? helper.adapterSelection(root, path, schema['x-input-objects-from'], schema['x-input-adapter-from']) : {};
    return typeof name === 'string' && name && !selected.conflict ? [{ name, adapter: selected.adapter }] : [];
  }
  const spec = schema['x-state-choice'];
  if (!spec) return [];
  const sourceBindings = helper.read(root, spec.bindings_path);
  const bindings = Array.isArray(sourceBindings) ? sourceBindings : [];
  const owner = helper.read(root, path.slice(0, -spec.owner_up));
  const rows = bindings.filter((row: any) => typeof row?.input_ref === 'string' && row.input_ref
    && (spec.kind === 'component' || row.component_id === owner?.[spec.component_field]));
  return [...new Map<string, { name: string; adapter?: string }>(rows.map((row: any) => {
    const adapters = [...new Set(bindings.filter((item: any) => item.input_ref === row.input_ref).map((item: any) => item.adapter).filter(Boolean))];
    const adapter = adapters.length === 1 ? String(adapters[0]) : undefined;
    return [keyOf(row.input_ref, adapter), { name: row.input_ref, adapter }];
  })).values()];
}

function ChoiceField(props: FieldProps) {
  const { schema, formData, fieldPathId, disabled, readonly, required, registry, onChange } = props;
  const context = registry.formContext as FieldContext;
  const root = context.rootData, path = [...(context.rootPath ?? []), ...fieldPathId.path];
  const catalogue = context.catalogue ?? { engines: [], input_forms: {}, system_inputs: {} };
  const project = context.project ?? {};
  const wanted = descriptionRequests(root, path, schema);
  const limited = wanted.slice(0, 200);
  const queries = useQueries({ queries: limited.map(item => ({
    queryKey: ['input-description', context.projectId, context.branchId, context.revision, item.name, item.adapter, context.readPaths],
    enabled: !!context.projectId && !!context.revision && !!project.items?.[item.name] && canDescribe(context, item.name),
    queryFn: () => request<Description>(branchUrl(context.projectId!, context.branchId!) + '/input-description?'
      + new URLSearchParams({ revision: context.revision!, object_name: item.name, ...(item.adapter ? { adapter: item.adapter } : {}) })),
    staleTime: Infinity,
  })) });
  const entries = new Map(limited.map((item, index) => [keyOf(item.name, item.adapter), {
    result: canDescribe(context, item.name) ? queries[index].data : undefined, pending: queries[index].isLoading,
    error: !canDescribe(context, item.name) ? 'Нужно чтение входа целиком.' : queries[index].error ? String(queries[index].error) : undefined,
  } as Entry]));
  const describe = (name: string, adapter?: string) => entries.get(keyOf(name, adapter)) ?? { error: 'Описание входа пока недоступно.' };
  let offered: Choices = { options: [] };
  if (schema['x-options-from']) offered.options = helper.choices(root, schema);
  else if (schema['x-project-types']) offered.options = helper.projectEntities(project, schema['x-project-types']);
  else if (schema['x-project-input']) offered.options = helper.projectInputs(project, catalogue);
  else if (schema['x-engine-kind']) offered.options = helper.engineChoices(catalogue, schema['x-engine-kind']);
  else if (schema['x-parameter-path']) offered = helper.parameterChoices(root, path, schema, project, catalogue);
  else if (schema['x-state-choice']) offered = helper.stateChoices(root, path, schema, project, describe);
  else if (schema['x-input-adapters-from']) {
    const name = helper.read(root, [...path.slice(0, -1), schema['x-input-adapters-from']]);
    offered.options = helper.inputAdapters(project.items?.[name], catalogue);
  } else if (schema['x-input-objects-from']) {
    const selection = schema['x-input-adapter-from'] ? helper.adapterSelection(root, path, schema['x-input-objects-from'], schema['x-input-adapter-from']) : {};
    const entry = wanted.length ? describe(wanted[0].name, wanted[0].adapter) : {};
    const binding = path.at(-3)==='model_bindings' ? helper.read(root,path.slice(0,-1)) : null;
    const component = binding && root.data?.components?.find((row:any)=>row.id===binding.component_id);
    const occupied = new Set((root.data?.model_bindings ?? []).filter((row:any)=>binding && row.input_ref===binding.input_ref
      && row.component_id!==binding.component_id).map((row:any)=>row.object_id));
    const candidates = (entry.result?.objects ?? []).filter(item=>(!component || item.roles.some(role=>component.roles.includes(role))) && !occupied.has(item.id));
    offered = { options: candidates.map(item => ({ value: item.id, label: item.title + ', ' + item.id })),
      pending: entry.pending, truncated: entry.result?.truncated, error: selection.conflict ? 'Для одного входа выберите один описатель.' : entry.error };
  }
  const serialized = formData === undefined || formData==='' && schema.minLength ? '' : JSON.stringify(formData);
  const storedPathHidden = schema['x-parameter-path'] && Array.isArray(formData) && formData.some(part => technicalField(String(part)));
  const selected = offered.options.find(item => JSON.stringify(item.value) === serialized);
  const incomplete = offered.truncated || wanted.length > 200;
  const missing = serialized !== '' && !offered.pending && !selected && !incomplete;
  const error = offered.error || (missing ? 'Сохранённое значение недоступно. Выберите разрешённый объект.' : '');
  const input = useRef<HTMLSelectElement>(null);
  useEffect(() => { input.current?.setCustomValidity(error); }, [error]);
  function choose(next: any) {
    if (disabled || readonly) return;
    const spec = schema['x-state-choice'];
    if (spec) {
      let updated = helper.replace(root, path, next);
      const ownerPath = path.slice(0, -spec.owner_up);
      if (spec.kind === 'component') {
        const sourcePath = [...ownerPath, spec.source_field];
        const options = helper.stateChoices(updated, sourcePath,
          { 'x-state-choice': { ...spec, kind: 'source', owner_up: 1 } }, project, describe).options;
        if (!options.some(item => item.value === helper.read(updated, sourcePath))) updated = helper.replace(updated, sourcePath, options.length === 1 ? options[0].value : undefined);
      }
      if (spec.kind === 'field' && (spec.unit_field || spec.unit_map)) {
        const unitPath = spec.unit_map ? [...ownerPath, ...spec.unit_map, path.at(-1)!] : [...path.slice(0, -1), spec.unit_field];
        updated = helper.replace(updated, unitPath, offered.options.find(item => item.value === next)?.unit);
      }
      context.updateRoot(updated);
    } else onChange(next, fieldPathId.path);
  }
  return <div className="domain-choice"><label htmlFor={fieldPathId.$id}>{schema.title ?? props.name}</label>
    <select ref={input} id={fieldPathId.$id} data-form-path={JSON.stringify(path)} value={serialized}
      required={required} disabled={disabled || readonly || offered.pending} onChange={event => choose(event.target.value ? JSON.parse(event.target.value) : undefined)}>
      <option value="">{offered.pending ? 'Чтение описания…' : schema['x-empty-label'] ?? 'Выберите значение'}</option>
      {!selected && serialized !== '' && <option value={serialized} disabled={!incomplete}>{storedPathHidden ? 'Выберите физическую величину' : readableName(formData,'Сохранённый выбор')}, {offered.pending ? 'чтение…' : incomplete ? 'вне загруженной части' : 'недоступно'}</option>}
      {offered.options.map((item: Choice) => <option key={JSON.stringify(item.value)} value={JSON.stringify(item.value)}>{readableName(item.label,'Объект')}</option>)}
    </select>{schema.description && <small>{schema.description}</small>}
    {selected?.hint && <small>{selected.hint}</small>}
    {selected?.current !== undefined && <small>Сейчас: {String(selected.current)} {selected.unit ?? '(единица не описана)'}</small>}
    {error && <small role="alert">{error}</small>}
    {(offered.truncated || wanted.length > 200) && <small>Описание ограничено; полный список доступен через операцию описания входа.</small>}
  </div>;
}

function VariantField(props: FieldProps) {
  const { schema, formData, fieldPathId } = props;
  const discriminator = schema['x-discriminator'];
  const selected = helper.variantSchema(schema, formData ?? {});
  const { oneOf: _choices, _resolvedVariant: _resolved, _excludedProperties: _excluded, ...view } = selected;
  return <DeclaredObjectField {...props} schema={view} onChange={(value, path, errors, id) => {
    if (path.length === fieldPathId.path.length + 1 && path.at(-1) === discriminator) {
      props.onChange(helper.switchVariant(schema, formData ?? {}, discriminator, value), fieldPathId.path, errors, id);
    } else props.onChange(value, path, errors, id);
  }} />;
}

function MappingKey({ name, label, disabled, rename }: { name: string; label: string; disabled: boolean; rename: (name: string) => void }) {
  const [text, setText] = useState(name);
  return <label>{label}<input value={text} disabled={disabled} onChange={event => setText(event.target.value)} onBlur={() => rename(text)} /></label>;
}

function MappingField(props: FieldProps) {
  const { schema, formData = {}, fieldPathId, registry, onChange, disabled, readonly } = props;
  const [error, setError] = useState('');
  const locked = !!(disabled || readonly);
  const childSchema = schema.additionalProperties as any;
  const set = (value: any) => onChange(value, fieldPathId.path);
  const entries = Object.entries(formData ?? {});
  return <fieldset className="domain-mapping" data-form-path={JSON.stringify(fieldPathId.path)} disabled={locked}><legend>{schema.title ?? props.name}</legend>
    {schema.description && <p>{schema.description}</p>}
    {entries.map(([key, value]) => <div key={key} className="domain-mapping-row">
      <MappingKey name={key} label={schema['x-key-title'] ?? 'Имя элемента'} disabled={locked} rename={next => {
        if (next === key) return;
        if (!next.trim() || ['__proto__', 'constructor', 'prototype'].includes(next) || Object.hasOwn(formData, next)) { setError('Нужно новое непустое имя элемента.'); return; }
        const renamed = schema['x-key-name'] && value && typeof value === 'object' ? { ...value, [schema['x-key-name']]: next } : value;
        set(Object.fromEntries(entries.map(([name, item]) => name === key ? [next, renamed] : [name, item]))); setError('');
      }} />
      <registry.fields.SchemaField {...props} schema={childSchema} name={key} formData={value} uiSchema={{}}
        errorSchema={props.errorSchema?.[key]}
        fieldPathId={{ $id: fieldPathId.$id + '_' + key, path: [...fieldPathId.path, key] }}
        onChange={onChange} required={true} />
      <button type="button" onClick={() => set(Object.fromEntries(entries.filter(([name]) => name !== key)))}>Удалить элемент {key}</button>
    </div>)}
    <button type="button" onClick={() => {
      const prefix = schema['x-key-prefix'] ?? 'item', separator = schema['x-key-separator'] ?? '_';
      let index = 1; while (Object.hasOwn(formData, prefix + separator + index)) index++;
      const key = prefix + separator + index;
      let value = helper.initial(childSchema) ?? null;
      if (schema['x-key-name']) value = { ...(value ?? {}), [schema['x-key-name']]: key };
      set({ ...formData, [key]: value });
    }}>Добавить элемент: {schema.title ?? props.name}</button>
    {error && <p role="alert">{error}</p>}
  </fieldset>;
}

function EngineParametersField(props: FieldProps) {
  const context = props.registry.formContext as FieldContext;
  const spec = props.schema['x-engine-parameters'];
  const parent = helper.read(context.rootData, props.fieldPathId.path.slice(0, -1)) ?? {};
  const id = 'engine:' + spec.kind + ':' + parent[spec.engine] + ':' + parent[spec.mode];
  const descriptor = context.forms?.[id];
  return <fieldset><legend>{props.schema.title ?? 'Параметры модуля'}</legend>
    {descriptor ? <ContractForm id={id} idPrefix={props.fieldPathId.$id + '_engine'} descriptor={descriptor}
      data={props.formData ?? {}} disabled={!!(props.disabled || props.readonly)} tagName="div" context={context as DomainContext}
      onChange={value => props.onChange(value, props.fieldPathId.path)} />
      : <p>Выберите установленный модуль и режим; неизвестные параметры доступны в JSON.</p>}
  </fieldset>;
}

function ModuleSettingsField(props: FieldProps) {
  const context = props.registry.formContext as FieldContext;
  const spec = props.schema['x-module-settings'];
  const offered = moduleContract.settingsSchema(props.schema, props.formData, context.catalogue!);
  const properties = { ...offered.properties, [spec.parameters]: { ...props.schema.properties?.[spec.parameters] as any, 'x-engine-parameters': spec } };
  return <native.ObjectField {...props} schema={{ ...props.schema, properties }} onChange={(value, path, errors, id) => {
    if (path.length === props.fieldPathId.path.length + 1 && [spec.engine, spec.mode].includes(path.at(-1))) {
      const next = { ...props.formData, [path.at(-1)!]: value };
      const shape = moduleContract.settingsSchema(props.schema, next, context.catalogue!);
      next[spec.parameters] = helper.initial(shape.properties[spec.parameters]);
      props.onChange(next, props.fieldPathId.path, errors, id);
    } else props.onChange(value, path, errors, id);
  }} />;
}

function OptionalTimeWindow({formData, fieldPathId, schema, onChange, disabled, readonly}:FieldProps) {
  const values = Array.isArray(formData) && formData.length ? formData : undefined;
  return <fieldset disabled={disabled || readonly}><label><input type="checkbox" checked={!!values}
    onChange={event=>onChange(event.target.checked ? [null,null] : undefined,fieldPathId.path)}/>
    Ограничить время: {schema.title}</label>
    {values && ['Начало, с','Конец, с'].map((label,index)=><label key={label}>{label}<input type="number" step="any"
      required value={values[index] ?? ''} onChange={event=>{
        const next=[...values];next[index]=event.target.value===''?null:event.target.valueAsNumber;onChange(next,fieldPathId.path);
      }}/></label>)}</fieldset>;
}

export function DomainSchemaField(props: FieldProps) {
  const schema = props.schema;
  const ui = { ...props.uiSchema };
  if (schema['x-hidden']) ui['ui:field'] = 'fixed';
  else if (props.name==='window_s' && !props.required && schema.type==='array' && schema.maxItems===2) ui['ui:field'] = OptionalTimeWindow;
  else if (schema['x-json']) ui['ui:field'] = 'json';
  else if (schema['x-engine-parameters']) ui['ui:field'] = EngineParametersField;
  else if (schema['x-module-settings'] && props.registry.formContext.catalogue) ui['ui:field'] = ModuleSettingsField;
  else if (schema['x-discriminator']) Object.assign(ui, { 'ui:field': VariantField, 'ui:fieldReplacesAnyOrOneOf': true });
  else if (choiceKeys.some(key => schema[key])) ui['ui:field'] = ChoiceField;
  else if (schema.type === 'object' && !schema.properties && typeof schema.additionalProperties === 'object') ui['ui:field'] = MappingField;
  else if (schema.type === 'object' && schema.properties) ui['ui:field'] = DeclaredObjectField;
  else if (schema['x-unit'] && ['number', 'integer'].includes(String(schema.type))) ui['ui:widget'] = 'quantity';
  else if (schema.type === 'boolean' || schema.enum && schema['x-enum-labels']) ui['ui:widget'] = 'domainEnum';
  if (schema.const !== undefined) ui['ui:readonly'] = true;
  if (props.fieldPathId.path.length === 1 && props.registry.formContext.readOnlyFields?.includes(props.fieldPathId.path[0])) ui['ui:readonly'] = true;
  return <native.SchemaField {...props} uiSchema={ui} />;
}

export function ModulePanel({ data, context, disabled, onChange, idPrefix }: { data: Record<string, any>; context: DomainContext;
  disabled: boolean; onChange: (value: Record<string, any>) => void; idPrefix: string }) {
  const scene = data.scenario;
  if (!scene) return null;
  return <details className="module-panel"><summary>Вычислительные модули входа</summary>
    <p>Выбор входит в новую конфигурацию. Регистрация модуля не подтверждает наличие научных входов или валидацию модели.</p>
    {roles.map(([kind, title]) => {
      const available = moduleContract.choices(data, context.catalogue, kind);
      const selected = (kind === 'training' ? scene.config?.training_module : scene.profile?.[kind]) ?? '';
      const id = 'engine:' + kind + ':' + selected, descriptor = context.forms[id];
      return <fieldset key={kind} disabled={disabled}><legend>{title}</legend>
        <label>{kind === 'twin' ? 'Внешний цифровой двойник динамики (L3)' : title + ': модуль'}<select value={selected} onChange={event => onChange(moduleContract.select(data, context.catalogue, kind, event.target.value))}>
          <option value="" disabled={!['observation', 'science', 'training'].includes(kind)}>Выключено / не выбрано</option>
          {selected && !available.some(engine => engine.plugin_id === selected) && <option value={selected} disabled>{readableName(selected,'Модель')}, недоступно</option>}
          {available.map(engine => <option key={engine.plugin_id} value={engine.plugin_id}>{engine.capabilities?.title ?? engine.plugin_id}</option>)}
        </select></label>
        {kind === 'twin' && <TwinConnectionHelp scene={scene} catalogue={context.catalogue} />}
        {descriptor && <ContractForm id={id} idPrefix={idPrefix + '_' + kind} tagName="div" descriptor={descriptor}
          data={scene.config?.module_parameters?.[selected] ?? {}} disabled={disabled} context={context}
          onChange={value => onChange({ ...data, scenario: { ...scene, config: { ...scene.config,
            module_parameters: { ...scene.config?.module_parameters, [selected]: value } } } })} />}
      </fieldset>;
    })}
  </details>;
}
