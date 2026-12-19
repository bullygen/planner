import {readableName, shownJson, technicalField} from '../presentation.ts';
import { Component, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import Form, {getDefaultRegistry} from '@rjsf/core';
import { createPrecompiledValidator } from '@rjsf/validator-ajv8';
import type { IconButtonProps, OptionalDataControlsTemplateProps, FieldProps, RJSFSchema, WidgetProps } from '@rjsf/utils';
import compiled from '../../generated/validators.ts';
import {FieldValue,fieldTitle} from '../world/authoring-library.tsx';
import ExperimentFields from './experiment-fields.tsx';
import { PassportFields } from './passport-fields.tsx';
import { PhysicalObject } from './physical-form.tsx';
import { DomainSchemaField } from './domain-fields.tsx';
import type { DomainContext, FieldContext } from './domain-fields.tsx';
import {inputContract, moduleContract, type FormDescriptor, type Path} from './input-contracts.ts';
import {engineOptions} from './module-model.js';
import TwinConnectionHelp from '../world/twin-connection-view.tsx';

// A precompiled validator is valid only for the complete schema it was built from.
export function canonical(value: unknown): string {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  if (value && typeof value === 'object') return '{' + Object.entries(value).sort(([a], [b]) => a.localeCompare(b))
    .map(([key, item]) => JSON.stringify(key) + ':' + canonical(item)).join(',') + '}';
  return JSON.stringify(value);
}

function UnitWidget(props: WidgetProps) {
  const { id, value, required, disabled, readonly, onChange, onBlur, onFocus, schema } = props;
  const unit = schema['x-unit'];
  return <div className="quantity-field"><input id={id} type="number" step="any" required={required} disabled={disabled}
    readOnly={readonly} value={value ?? ''} onChange={event => onChange(event.target.value === '' ? undefined : Number(event.target.value))}
    onBlur={event => onBlur(id, event.target.value)} onFocus={event => onFocus(id, event.target.value)} />
    {typeof unit === 'string' && <span>{unit}</span>}</div>;
}

// The default icon buttons require a separate Bootstrap glyph font.
function formAction(label: string) {
  return ({id, onClick, disabled}: IconButtonProps) =>
    <button className="form-action" type="button" id={id} onClick={onClick} disabled={disabled}>{label}</button>;
}
const ButtonTemplates = {
  ...getDefaultRegistry().templates.ButtonTemplates,
  AddButton: formAction('Добавить запись'), CopyButton: formAction('Копировать'),
  MoveUpButton: formAction('Выше'), MoveDownButton: formAction('Ниже'),
  RemoveButton: formAction('Удалить запись'), ClearButton: formAction('Очистить'),
};
function OptionalDataControlsTemplate({id, onAddClick, onRemoveClick}: OptionalDataControlsTemplateProps) {
  if (!onAddClick && !onRemoveClick) return null;
  return <button className="form-action" type="button" id={id} onClick={onAddClick ?? onRemoveClick}>
    {onAddClick ? 'Задать значение' : 'Убрать значение'}
  </button>;
}

function EnumWidget({ id, value, required, disabled, readonly, onChange, schema }: WidgetProps) {
  const values = schema.enum ?? (schema.type === 'boolean' ? [true, false] : []);
  const encoded = value === undefined ? '' : JSON.stringify(value);
  return <select id={id} value={encoded} required={required} disabled={disabled || readonly} onChange={event => onChange(event.target.value ? JSON.parse(event.target.value) : undefined)}>
    <option value="">Не задано</option>
    {encoded && !values.some(item => JSON.stringify(item) === encoded) && <option value={encoded} disabled>{readableName(value, 'Сохранённый выбор')}, недоступно</option>}
    {values.map(item => <option key={JSON.stringify(item)} value={JSON.stringify(item)}>{schema['x-enum-labels']?.[String(item)] ?? (item === true ? 'Да' : item === false ? 'Нет' : String(item))}</option>)}
  </select>;
}

function JsonField({ name, schema, formData, disabled, readonly, onChange, fieldPathId }: FieldProps) {
  const [text, setText] = useState(JSON.stringify(formData, null, 2) ?? '');
  const [error, setError] = useState('');
  useEffect(() => { setText(JSON.stringify(formData, null, 2) ?? ''); }, [formData]);
  if (formData && typeof formData === 'object' && shownJson(formData) !== JSON.stringify(formData, null, 2)) {
    return <FieldValue field={readableName(schema.title ?? name, 'Параметры модели')} value={formData} disabled={disabled || readonly}
      onChange={next => onChange(next, fieldPathId.path)} />;
  }
  return <div><label htmlFor={fieldPathId.$id}>{name} (JSON)</label><textarea id={fieldPathId.$id} value={text} rows={2} disabled={disabled || readonly} onChange={event => {
    setText(event.target.value);
    try { onChange(event.target.value.trim() ? JSON.parse(event.target.value) : undefined, fieldPathId.path); setError(''); }
    catch { setError('Незавершённый JSON; последнее корректное значение сохранено.'); }
  }} />{error && <small role="alert">{error}</small>}</div>;
}

class FormBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() { return this.state.failed ? <p role="alert">Форма недоступна для этой схемы. Черновик сохранён; используйте JSON.</p> : this.props.children; }
}

function JsonProperty({ value, disabled, onChange }: {
  value: unknown; disabled: boolean; onChange: (value: unknown) => void;
}) {
  const stored = JSON.stringify(value, null, 2) ?? '';
  const [draft, setDraft] = useState(stored);
  useEffect(() => setDraft(stored), [stored]);
  if (value && typeof value === 'object' && shownJson(value) !== stored) {
    return <FieldValue field="Параметры модели" value={value} disabled={disabled} onChange={onChange} />;
  }
  return <textarea disabled={disabled} value={draft} rows={3} onChange={event => {
    const field = event.currentTarget;
    setDraft(field.value);
    try {
      const next = field.value.trim() ? JSON.parse(field.value) : undefined;
      field.setCustomValidity('');
      onChange(next);
    } catch {
      field.setCustomValidity('Завершите JSON этого поля.');
      field.reportValidity();
    }
  }} />;
}

/** Trusted provider schemas can arrive after the browser bundle was installed. */
function ProviderFields({ descriptor, data, disabled, onChange, onSubmit, submitLabel, tagName, readOnlyFields }: {
  descriptor: FormDescriptor; data: Record<string, unknown>; disabled: boolean;
  onChange: (data: Record<string, unknown>) => void; onSubmit?: (data: Record<string, unknown>) => void;
  submitLabel?: string; tagName: 'form' | 'div'; readOnlyFields?: string[];
}) {
  const Tag = tagName;
  function change(key: string, value: unknown) {
    const next = { ...data, [key]: value };
    if (value === undefined) delete next[key];
    onChange(next);
  }
  return <Tag className="contract-form" onSubmit={event => { event.preventDefault(); onSubmit?.(data); }}>
    {Object.entries(descriptor.schema.properties ?? {}).map(([key, definition]) => {
      if (technicalField(key) || !definition || typeof definition !== 'object') return null;
      const field = definition as RJSFSchema;
      const locked = disabled || !!field.readOnly || !!field['x-fixed'] || field.const !== undefined || !!readOnlyFields?.includes(key);
      const required = descriptor.schema.required?.includes(key) ?? false;
      const value = data[key] ?? field.const;
      const choices = field.enum ?? (field.type === 'boolean' ? [true, false] : undefined);
      let control;
      if (choices) {
        control = <select disabled={locked} required={required} value={value === undefined ? '' : JSON.stringify(value)}
          onChange={e => change(key, e.target.value ? JSON.parse(e.target.value) : undefined)}>
          <option value="">Не задано</option>{choices.map(option =>
            <option key={JSON.stringify(option)} value={JSON.stringify(option)}>{String(option)}</option>)}</select>;
      } else if (field.type === 'number' || field.type === 'integer') {
        control = <input type="number" disabled={locked} required={required} value={typeof value === 'number' ? value : ''}
          min={field.minimum} max={field.maximum} step={field.multipleOf ?? (field.type === 'integer' ? 1 : 'any')}
          onChange={e => change(key, Number.isFinite(e.target.valueAsNumber) ? e.target.valueAsNumber : undefined)} />;
      } else if (field.type === 'string' || typeof field.const === 'string') {
        control = <input disabled={locked} required={required} value={typeof value === 'string' ? value : ''}
          minLength={field.minLength} maxLength={field.maxLength} onChange={e => change(key, e.target.value)} />;
      } else {
        control = <JsonProperty disabled={locked} value={value} onChange={next => change(key, next)} />;
      }
      return <label key={key}>{field.title ?? (descriptor.kind==='engine-parameters' ? fieldTitle(key) : key)}{typeof field['x-unit'] === 'string' && ', ' + field['x-unit']}
        {control}{field.description && <small>{field.description}</small>}</label>;
    })}
    {onSubmit && <button type={tagName === 'form' ? 'submit' : 'button'} disabled={disabled}
      onClick={tagName === 'div' ? () => onSubmit(data) : undefined}>{submitLabel ?? 'Сохранить конфигурацию'}</button>}
  </Tag>;
}

function EngineParametersField(props: FieldProps) {
  const context = props.registry.formContext as FieldContext;
  const spec = props.schema['x-engine-parameters'];
  const parent = inputContract.read(context.rootData, props.fieldPathId.path.slice(0, -1)) ?? {};
  const id = 'engine:' + spec.kind + ':' + parent[spec.engine] + ':' + parent[spec.mode];
  const descriptor = context.forms?.[id];
  return <fieldset><legend>{props.schema.title ?? 'Параметры модуля'}</legend>
    {descriptor ? <ContractForm id={id} idPrefix={props.fieldPathId.$id + '_engine'} descriptor={descriptor}
      data={props.formData ?? {}} disabled={!!(props.disabled || props.readonly)} tagName="div" context={context as DomainContext}
      onChange={value => props.onChange(value, props.fieldPathId.path)} />
      : <p>Выберите установленный модуль и режим; неизвестные параметры доступны в JSON.</p>}
  </fieldset>;
}

function ModulePanel({ data, context, disabled, onChange, idPrefix }: { data: Record<string, any>; context: DomainContext;
  disabled: boolean; onChange: (value: Record<string, any>) => void; idPrefix: string }) {
  const scene = data.scenario;
  if (!scene) return null;
  return <details className="module-panel"><summary>Вычислительные модули входа</summary>
    <p>Выбор входит в новую конфигурацию. Регистрация модуля не подтверждает наличие научных входов или валидацию модели.</p>
    {moduleContract.roles.map(({kind, title, optional}) => {
      const available = engineOptions(moduleContract.choices(data, context.catalogue, kind));
      const selected = (kind === 'training' ? scene.config?.training_module : scene.profile?.[kind]) ?? '';
      const id = 'engine:' + kind + ':' + selected, descriptor = context.forms[id];
      return <fieldset key={kind} disabled={disabled}><legend>{title}</legend>
        <label>{kind === 'twin' ? 'Внешний цифровой двойник динамики (L3)' : title + ': модуль'}<select value={selected} onChange={event => onChange(moduleContract.select(data, context.catalogue, kind, event.target.value))}>
          <option value="" disabled={!optional}>Выключено / не выбрано</option>
          {selected && !available.some(engine => engine.value === selected) && <option value={selected} disabled>{readableName(selected,'Модель')}, недоступно</option>}
          {available.map(engine => <option key={engine.value} value={engine.value}>{engine.label}</option>)}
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

export default function ContractForm({ id, descriptor, data, disabled, onChange, onSubmit, submitLabel, context, tagName = 'form', idPrefix,
  rootData, rootPath, onRootChange, readOnlyFields }:
  { id: string; descriptor: FormDescriptor; data: Record<string, unknown>; disabled: boolean;
    onChange: (data: Record<string, unknown>) => void; onSubmit?: (data: Record<string, unknown>) => void; submitLabel?: string;
    context?: DomainContext; tagName?: 'form' | 'div'; idPrefix?: string; rootData?: any; rootPath?: Path;
    onRootChange?: (value: any) => void; readOnlyFields?: string[] }) {
  const [prepared, setPrepared] = useState<{ schema: RJSFSchema; functions: any } | null>(null);
  useEffect(() => {
    let active = true;
    setPrepared(null);
    const load = (compiled as unknown as Record<string, () => Promise<{ default: { schema: RJSFSchema; functions: any } }>>)[id];
    if (load) void load().then(module => { if (active) setPrepared(module.default); }).catch(() => { if (active) setPrepared(null); });
    return () => { active = false; };
  }, [id]);
  const matches = prepared && canonical(prepared.schema) === canonical(descriptor.schema);
  const validator = useMemo(() => matches ? createPrecompiledValidator(prepared.functions, prepared.schema) : null, [prepared, matches]);
  if (descriptor.unsupported_assertions?.length) return <p role="status">Схема использует неподдерживаемые редактором условия: {descriptor.unsupported_assertions.join(', ')}. Используйте JSON и серверную проверку.</p>;
  if (!Object.hasOwn(compiled, id) && descriptor.schema.type === 'object' && descriptor.schema.properties) {
    if (id==='type:ExperimentIntent' && data.scenario) return <section className="contract-form">
      <ExperimentFields {...{data,disabled,onChange}}/>
      {context && ['spacecraft','svlbi'].includes((data.scenario as any)?.scenario) && <PassportFields {...{context,data,disabled,onChange}}/>}
      <FieldValue field="Все поля физического входа" value={data} disabled={disabled}
        readOnlyFields={readOnlyFields} onChange={onChange}/>
      {onSubmit && <button type="button" disabled={disabled} onClick={()=>onSubmit(data)}>{submitLabel ?? 'Сохранить конфигурацию'}</button>}
    </section>;
    return <ProviderFields key={id} {...{ descriptor, data, disabled, onChange, onSubmit, submitLabel, tagName, readOnlyFields }} />;
  }
  if (!validator) return <p role="status">Для этой схемы пока нет формы. Используйте JSON; сохранение проверяет сервер.</p>;
  // Keep the installed validation schema intact. Dynamic providers and precompiled
  // forms use the same display names for training parameters.
  const trainingLabels=id.startsWith('engine:training:')?Object.fromEntries(
    Object.entries(descriptor.schema.properties??{}).filter(([key,rule])=>
      typeof rule==='object' && !rule.title && fieldTitle(key)!==key)
      .map(([key])=>[key,{'ui:title':fieldTitle(key)}])):{};
  return <FormBoundary key={id}><div className="contract-form">
    {context && id==='input:spacecraft_model' && <PassportFields {...{context,data,onChange,disabled}}/>}
    <Form tagName={tagName} idPrefix={idPrefix ?? id.replace(/[^a-zA-Z0-9]/g, '_')} schema={prepared!.schema} validator={validator}
    formData={data} disabled={disabled} templates={{ButtonTemplates, OptionalDataControlsTemplate,
      ...(['input:spacecraft_model','input:antenna_model','input:antennaarray'].includes(id) ? {ObjectFieldTemplate:PhysicalObject} : {})}} widgets={{ quantity: UnitWidget, domainEnum: EnumWidget }} fields={{ SchemaField: DomainSchemaField, fixed: () => null, json: JsonField, engineParameters: EngineParametersField }}
    formContext={{ ...context, rootData: rootData ?? data, rootPath: rootPath ?? [], updateRoot: onRootChange ?? onChange, readOnlyFields }} uiSchema={{ ...trainingLabels, 'ui:globalOptions': { enableOptionalDataFieldForType: ['object', 'array'] } }}
    experimental_defaultFormStateBehavior={{ arrayMinItems: { populate: 'never' }, emptyObjectFields: 'skipDefaults', constAsDefaults: 'never' }}
    onChange={event => onChange(event.formData ?? {})} onSubmit={event => onSubmit?.(event.formData ?? {})}>
    {onSubmit ? <button type={tagName==='div'?'button':'submit'} disabled={disabled} onClick={tagName==='div' ? ()=>onSubmit(data) : undefined}>{submitLabel ?? 'Сохранить конфигурацию'}</button> : <span />}
  </Form>{descriptor.kind === 'configuration' && data.type === 'ExperimentIntent' && context && <ModulePanel data={data} context={context}
    disabled={disabled} onChange={onChange} idPrefix={idPrefix ?? id.replace(/[^a-zA-Z0-9]/g, '_')} />}</div></FormBoundary>;
}
