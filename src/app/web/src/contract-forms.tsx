import { Component, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import Form from '@rjsf/core';
import { createPrecompiledValidator } from '@rjsf/validator-ajv8';
import type { FieldProps, RJSFSchema, WidgetProps } from '@rjsf/utils';
import compiled from '../generated/validators.ts';
import { DomainSchemaField, ModulePanel } from './domain-fields.tsx';
import type { DomainContext } from './domain-fields.tsx';
import type { Path } from './input-contracts.ts';

export type FormDescriptor = { kind: string; title: string; schema: RJSFSchema; draft: Record<string, unknown>;
  source_schema_sha256?: string; unsupported_assertions?: string[] };

// Compare the entire schema, not a provider name or a version label. A foreign or
// changed contract keeps its JSON editor until validators are built for it.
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

function EnumWidget({ id, value, required, disabled, readonly, onChange, schema }: WidgetProps) {
  const values = schema.enum ?? (schema.type === 'boolean' ? [true, false] : []);
  const encoded = value === undefined ? '' : JSON.stringify(value);
  return <select id={id} value={encoded} required={required} disabled={disabled || readonly} onChange={event => onChange(event.target.value ? JSON.parse(event.target.value) : undefined)}>
    <option value="">Не задано</option>
    {encoded && !values.some(item => JSON.stringify(item) === encoded) && <option value={encoded} disabled>{String(value)} · недоступно</option>}
    {values.map(item => <option key={JSON.stringify(item)} value={JSON.stringify(item)}>{schema['x-enum-labels']?.[String(item)] ?? (item === true ? 'Да' : item === false ? 'Нет' : String(item))}</option>)}
  </select>;
}

function JsonField({ name, formData, disabled, readonly, onChange, fieldPathId }: FieldProps) {
  const [text, setText] = useState(JSON.stringify(formData, null, 2) ?? '');
  const [error, setError] = useState('');
  useEffect(() => { setText(JSON.stringify(formData, null, 2) ?? ''); }, [formData]);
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
  if (!validator) return <p role="status">Для этой версии схемы форма ещё не собрана. Используйте JSON; сохранение проверяет сервер.</p>;
  return <FormBoundary key={id}><div className="contract-form"><Form tagName={tagName} idPrefix={idPrefix ?? id.replace(/[^a-zA-Z0-9]/g, '_')} schema={prepared!.schema} validator={validator}
    formData={data} disabled={disabled} widgets={{ quantity: UnitWidget, domainEnum: EnumWidget }} fields={{ SchemaField: DomainSchemaField, fixed: () => null, json: JsonField }}
    formContext={{ ...context, rootData: rootData ?? data, rootPath: rootPath ?? [], updateRoot: onRootChange ?? onChange, readOnlyFields }} uiSchema={{ 'ui:globalOptions': { enableOptionalDataFieldForType: ['object', 'array'] } }}
    experimental_defaultFormStateBehavior={{ arrayMinItems: { populate: 'never' }, emptyObjectFields: 'skipDefaults', constAsDefaults: 'never' }}
    onChange={event => onChange(event.formData ?? {})} onSubmit={event => onSubmit?.(event.formData ?? {})}>
    {onSubmit ? <button type="submit" disabled={disabled}>{submitLabel ?? 'Сохранить конфигурацию'}</button> : <span />}
  </Form>{descriptor.kind === 'configuration' && data.type === 'ExperimentIntent' && context && <ModulePanel data={data} context={context}
    disabled={disabled} onChange={onChange} idPrefix={idPrefix ?? id.replace(/[^a-zA-Z0-9]/g, '_')} />}</div></FormBoundary>;
}
