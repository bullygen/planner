import { requestId } from '../request-id.ts';
import GeneratorFiles from './generator-files.tsx';
import JobLog from '../workflow/job-log.tsx';
import { diagnosticText, shownJson, readableName } from '../presentation.ts';
import { useEffect, useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, projectUrl, request } from '../api.ts';
import type { DomainContext } from '../forms/domain-fields.tsx';
import RunSettings from '../workflow/run-settings.tsx';
import { budgetErrors, environmentError } from '../workflow/submission.ts';
import type { Budget, EnvironmentChoice, RunOptions } from '../workflow/submission.ts';

import { execution, fieldNames, fields, mergeSettings } from './generator-draft.ts';
import type { Execution, Fields } from './generator-draft.ts';
type Recipe = { version: number; base_revision: string; configuration: Record<string, any>; execution: Execution;
  generator_id: string | null; data_files: string[]; output_name: string; capabilities: string[];
  execution_editable: boolean; full_edit: boolean; protected: boolean };
type Pending = { action: 'settings' | 'file' | 'apply' | 'submit' | 'preview' | 'adopt'; path: string; body: Record<string, any>; key: string };
type Receipt = { workspace_version: number; script_request: string; revision: string; definition_name: string };
type Preview = { request_id: string; version: number; base_revision: string; status: string; entities: { name: string; type: string; state: string }[] };
type Local = { pending?: Pending; applied?: Receipt; job?: string; preview?: Preview; accepted?: string[];
  settings?: Fields; settingsBase?: Execution; files?: Record<string, { text: string; savedText: string; version: number }>; environment?: EnvironmentChoice; budget?: Budget };
const terminal = new Set(['COMPLETE', 'FAILED', 'CANCELLED']);

export default function GeneratorControls({ context, name }: { context: DomainContext; name: string }) {
  const queries = useQueryClient();
  const [workspace, setWorkspace] = useState(''), workspaceRef = useRef('');
  const [recipe, setRecipe] = useState<Recipe | null>(null), [options, setOptions] = useState<RunOptions>();
  const [local, setLocal] = useState<Local>({}), live = useRef<Local>({});
  const [opening, setOpening] = useState(false);
  const [busy, setBusy] = useState(false), [message, setMessage] = useState('');
  const [file, setFile] = useState('');
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const base = projectUrl(context.projectId), url = base + '/workspaces/' + workspace;
  const storageKey = (id: string) => 'aps-preparation:' + id + ':' + name;
  function retain(next: Local) {
    if (!mounted.current) return;
    live.current = next; setLocal(next);
    sessionStorage.setItem(storageKey(workspaceRef.current), JSON.stringify(next));
  }
  function edit(change: Partial<Local>) {
    try { retain({ ...live.current, ...change }); }
    catch { setMessage(diagnosticText('2129_UI_PREPARATION_DRAFT_NOT_SAVED: Не удалось сохранить черновик вкладки. Оставьте окно открытым до сохранения.')); }
  }
  async function refresh(id = workspaceRef.current) {
    const ws = await request<{ version: number; current_project_revision: string }>(base + '/workspaces/' + id);
    const current = await request<Recipe>(base + '/workspaces/' + id + '/generator?' + new URLSearchParams({ object_name: name, base_revision: ws.current_project_revision }));
    setRecipe(current); return current;
  }
  async function open() {
    setOpening(true); setBusy(true); setMessage('');
    try {
      const ws = await request<{ id: string }>(base + '/workspaces', { branch_id: context.branchId, revision: context.revision, graph_name: '', prepared_object: name });
      workspaceRef.current = ws.id; setWorkspace(ws.id);
      await refresh(ws.id);
      const available = await request<RunOptions>(base + '/run-options');
      available.environments = available.environments.map(row => ({ ...row, available: row.available && !!row.container_image }));
      setOptions(available);
      let saved: Local | null;
      try {
        saved = JSON.parse(sessionStorage.getItem(storageKey(ws.id)) ?? '{}');
      } catch { saved = null; }
      if (!saved || typeof saved !== 'object' || Array.isArray(saved)
          || saved.pending && (!['settings', 'file', 'apply', 'submit', 'preview', 'adopt'].includes(saved.pending.action)
            || !/^\/(generator|files|scripts|scripts\/jobs|preparations|preparations\/[a-f0-9]{32}\/apply)$/.test(saved.pending.path))) {
        saved = {};
        setMessage(diagnosticText('2147_UI_SAVED_PREPARATION_INVALID: Сохранённый черновик вкладки повреждён; серверные файлы сохранены.'));
      }
      retain({ ...saved, budget: saved.budget ?? structuredClone(available.budget.limits.worker) });
    } catch (error) { setMessage(String(error)); } finally { setOpening(false); setBusy(false); }
  }
  const job = useQuery({ queryKey: ['generator-job', context.projectId, workspace, local.job], enabled: !!workspace && !!local.job,
    queryFn: () => request<{ status: string; phase?: string; error?: unknown }>(url + '/jobs/' + local.job),
    refetchInterval: query => terminal.has(query.state.data?.status ?? '') ? false : 1000 });
  const jobs = useQuery({ queryKey: ['generator-jobs', context.projectId, workspace, local.job], enabled: !!workspace,
    queryFn: () => request<{ jobs: { id: string; status: string; operation: string; object_name: string }[] }>(url + '/jobs') });
  const editable = !!recipe?.full_edit && !recipe.protected;
  const runnable = editable && !!recipe?.capabilities.includes('run');
  const merged = recipe && mergeSettings(recipe.execution, local.settings, local.settingsBase, local.environment?.manifest_digest);
  const values = merged?.values;
  const conflicts = merged?.conflicts ?? [];
  const digest = values?.runtime_digest;
  function environmentFor(target?: string | null): EnvironmentChoice {
    if (local.environment && local.environment.manifest_digest === target) return local.environment;
    const row = options?.environments.find(row => row.available && row.manifest_digest === target);
    return row ? { id: row.id, revision: row.revision, manifest_digest: row.manifest_digest } : null;
  }
  const environment = local.environment === null && (!recipe?.execution_editable || !!local.settings) ? null
    : !recipe?.execution_editable && local.environment ? local.environment : environmentFor(digest);
  const budget = local.budget ?? null;
  function editSettings(value: Fields, choice: EnvironmentChoice) {
    if (recipe) edit({ settings: { argv: value.argv, environment: value.environment, inputs: value.inputs, seed: value.seed },
      settingsBase: recipe.execution, environment: choice });
  }
  function resolveSettings(useServer: boolean) {
    if (!values || !recipe) return;
    const selected = { ...values };
    const server = { ...fields(recipe.execution), runtime_digest: recipe.execution.runtime_digest ?? '' };
    if (useServer) for (const key of conflicts) selected[key] = server[key];
    editSettings(selected, environmentFor(selected.runtime_digest));
  }
  const settingsDirty = !!recipe?.execution_editable && !!merged?.dirty;
  const filesDirty = Object.values(local.files ?? {}).some(value => value.text !== value.savedText);
  const invalidRun = !options || !budget || !environment || !!environmentError(environment, options)
    || budgetErrors(budget, options.budget.limits.worker).length > 0;
  async function complete(pending: Pending, result: any) {
    const next = { ...live.current, pending: undefined };
    if (result.version || result.workspace_version) next.files = Object.fromEntries(Object.entries(next.files ?? {}).map(([path, value]) =>
      [path, value.version === pending.body.version ? { ...value, version: result.version ?? result.workspace_version } : value]));
    if (pending.action === 'settings') {
      next.applied = undefined;
      const sent: Execution = pending.body.execution;
      next.settingsBase = sent;
      if (!mergeSettings(sent, next.settings, sent, next.environment?.manifest_digest).dirty) {
        next.settings = undefined; next.settingsBase = undefined;
      }
      setMessage(next.settings ? 'Предыдущее сохранение подтверждено; новый текст оставлен черновиком.'
        : 'Настройки записаны в manifest. Для нового мира выполните подготовку.');
    } else if (pending.action === 'file') {
      next.applied = undefined;
      next.files = { ...next.files };
      for (const [path, text] of Object.entries(pending.body.changes)) {
        if (next.files[path]) next.files[path] = { ...next.files[path], savedText: String(text), version: result.version };
      }
      setMessage(Object.values(next.files).some(value => value.text !== value.savedText)
        ? 'Прежний файл сохранён. Новый текст остался в черновике.'
        : 'Файл сохранён. Принятый мир остаётся прежним до новой подготовки.');
    } else if (pending.action === 'apply') {
      next.applied = result; next.job = undefined; next.preview = undefined; next.accepted = undefined;
      setMessage('Программа закреплена. Отправьте её в очередь.');
    } else if (pending.action === 'submit') {
      next.job = result.job_id; next.preview = undefined; next.accepted = undefined;
      setMessage('Задание принято. Закрытие панели не останавливает расчёт.');
    } else if (pending.action === 'preview') {
      next.preview = result; setMessage('Проверен состав снимка. Принятие дополнительно проверит конфигурации; физическая и научная приёмка выполняются отдельно.');
    } else {
      next.accepted = result.objects; next.preview = undefined; next.applied = undefined;
      setMessage('Снимок принят. Подготовленные объекты доступны в проекте.');
    }
    retain(next);
    if (pending.action === 'adopt' || pending.action === 'apply')
      await queries.invalidateQueries({ queryKey: ['branch', context.projectId, context.branchId] });
    if (mounted.current && pending.action !== 'submit') await refresh();
  }
  async function send(action: Pending['action'], path: string, body: Record<string, any>) {
    if (live.current.pending && live.current.pending.action !== action) throw new Error(diagnosticText('2132_UI_PREPARATION_RETRY_REQUIRED: Сначала повторите неподтверждённый запрос.'));
    const pending = live.current.pending ?? { action, path, body: structuredClone(body), key: requestId() };
    retain({ ...live.current, pending });
    try { await complete(pending, await request(url + pending.path, pending.body, pending.key)); }
    catch (error) {
      if (error instanceof ApiError && error.status >= 400 && error.status < 500) retain({ ...live.current, pending: undefined });
      throw error;
    }
  }
  async function perform(fn: () => Promise<unknown>) {
    setBusy(true); setMessage('');
    try { await fn(); } catch (error) { setMessage(String(error)); } finally { setBusy(false); }
  }
  async function loadFile(path: string) {
    if (!recipe || !path) return;
    const value = await request<{ text: string; version: number }>(url + '/file?' + new URLSearchParams({ path }));
    if (value.version !== recipe.version) throw new Error(diagnosticText('2130_UI_PREPARATION_FILES_CHANGED: Файлы изменились. Перечитайте подготовку; текущий текст не потерян.'));
    setFile(path);
    const previous = live.current.files?.[path];
    if (previous && previous.text !== previous.savedText && value.text !== previous.savedText)
      throw new Error(diagnosticText('2128_UI_PREPARATION_DRAFT_CONFLICT: Файл изменён и на сервере, и в черновике. Сравните оба текста в IDE. Черновик сохранён.'));
    edit({ files: { ...live.current.files, [path]: { text: previous && previous.text !== previous.savedText ? previous.text : value.text,
      savedText: value.text, version: value.version } } });
  }
  return <section className="generator-controls" aria-label="Подготовка мира и целей">
    <button disabled={busy} onClick={() => void open()}>{recipe ? 'Перечитать подготовку' : 'Подготовить из кода'}</button>
    {recipe && values && <>
      <p>{recipe.generator_id ?? 'Пользовательская программа'}, {recipe.configuration.entrypoint}</p>
      <details><summary>Параметры и файлы подготовки</summary>
        <p>Настройки меняют личный код. Конфигурации мира публикуются только после выполнения и принятия снимка.</p>
        {!!conflicts.length && <div role="alert"><p>{diagnosticText('2134_UI_PREPARATION_SETTINGS_CONFLICT: Настройки изменились в рабочей области. Выберите значения для совпавших правок.')}</p>
          <dl>{conflicts.map(key => <div key={key}><dt>{fieldNames[key]}</dt>
            <dd>В файле: <code>{key === 'runtime_digest' ? 'Вычислительное окружение' : fields(recipe.execution)[key]}</code></dd>
            <dd>Ваш черновик: <code>{values[key]}</code></dd></div>)}</dl>
          <button disabled={busy || !!local.pending} onClick={() => resolveSettings(true)}>Взять значения из файла</button>
          <button disabled={busy || !!local.pending} onClick={() => resolveSettings(false)}>Оставить значения черновика</button></div>}
        {(['seed', 'argv', 'environment'] as const).map(key => <label key={key}>
          {{ seed: 'Seed подготовки', argv: 'Аргументы программы (JSON)', environment: 'Переменные APS_USER (JSON)' }[key]}
          {key === 'seed' ? <input disabled={opening || !editable || !recipe.execution_editable || !!conflicts.length} value={values[key]} onChange={event => editSettings({ ...values, [key]: event.target.value }, environment)} />
            : <textarea disabled={opening || !editable || !recipe.execution_editable || !!conflicts.length} value={values[key]} onChange={event => editSettings({ ...values, [key]: event.target.value }, environment)} />}
        </label>)}
        <GeneratorFiles project={context.projectId} encoded={values.inputs} saved={recipe.execution.inputs}
          disabled={opening || !editable || !recipe.execution_editable || !!conflicts.length}
          change={inputs=>editSettings({...values,inputs},environment)} />
        <button disabled={busy || !editable || !recipe.execution_editable || !environment || !!local.pending || !settingsDirty || !!conflicts.length}
          onClick={() => void perform(() => send('settings', '/generator', { version: recipe.version, base_revision: recipe.base_revision, object_name: name,
            execution: execution(values, environment!.manifest_digest) }))}>Сохранить настройки подготовки</button>
        {!recipe.execution_editable && <p>Для изменения настроек нужен объявленный generator и полные права редактирования. Исходные файлы доступны в IDE.</p>}
        {!!recipe.data_files.length && <>
          <label>Файл данных<select aria-label="Файл данных" value={file} onChange={event => void perform(() => loadFile(event.target.value))} disabled={busy}>
            <option value="">Выберите файл</option>{recipe.data_files.map(path => <option key={path}>{path}</option>)}</select></label>
          {file && local.files?.[file] && <><label>Содержимое файла данных<textarea aria-label="Содержимое файла данных" disabled={!editable} value={local.files[file].text}
            onChange={event => edit({ files: { ...local.files, [file]: { ...local.files![file], text: event.target.value } } })} /></label>
            <button disabled={busy || !editable || !!local.pending} onClick={() => void perform(() => send('file', '/files', {
              version: local.files![file].version, changes: { [file]: local.files![file].text } }))}>Сохранить файл данных</button></>}
        </>}
      </details>
      <details><summary>Окружение и бюджет подготовки</summary><RunSettings options={options} budget={budget} environment={environment}
        disabled={busy || !!local.pending || !!conflicts.length} requireEnvironment onBudget={value => edit({ budget: value })} onEnvironment={value => recipe.execution_editable ? editSettings(values, value) : edit({ environment: value })} /></details>
      {settingsDirty && <p>Настройки отличаются от кода. Сохраните их перед подготовкой.</p>}
      {filesDirty && <p>Файл данных содержит несохранённый черновик.</p>}
      {!runnable && <p>Подготовка новой программы из личных файлов требует прав редактирования и запуска в рабочей ветви.</p>}
      <button disabled={busy || !runnable || settingsDirty || filesDirty || !!local.pending || invalidRun}
        onClick={() => void perform(() => send('apply', '/scripts', { version: recipe.version, base_revision: recipe.base_revision,
          name: 'prepare-' + requestId(), configuration: recipe.configuration }))}>Закрепить сохранённую программу</button>
      {local.applied && local.applied.workspace_version === recipe.version && local.applied.revision === recipe.base_revision && <button disabled={busy || !runnable || !!local.pending || invalidRun || settingsDirty || filesDirty}
        onClick={() => void perform(() => send('submit', '/scripts/jobs', { version: recipe.version, script_request: local.applied!.script_request,
          budget, environment: { id: environment!.id, revision: environment!.revision } }))}>Запустить подготовку</button>}
      {local.job && <p role="status">Задание, {job.data?.status ?? 'Загрузка состояния'} {job.data?.phase ?? ''}</p>}
      {!!jobs.data?.jobs.some(row => row.operation === 'run_script') && <label>Сохранённое задание подготовки<select aria-label="Сохранённое задание подготовки" value={local.job ?? ''} disabled={busy || !!local.pending}
        onChange={event => edit({ job: event.target.value || undefined, preview: undefined, accepted: undefined })}>
        <option value="">Выберите задание этой рабочей области</option>{jobs.data.jobs.filter(row => row.operation === 'run_script').map(row =>
          <option key={row.id} value={row.id}>{readableName(row.object_name)}, {row.status}</option>)}
      </select></label>}
      {job.error && <p role="alert">{String(job.error)}</p>}
      {job.data?.error != null && <pre>{shownJson(job.data.error)}</pre>}
      {local.job && job.data?.status === 'FAILED' && <JobLog project={context.projectId} job={local.job}/>}
      {job.data?.status === 'COMPLETE' && <button disabled={busy || !editable || !!local.pending}
        onClick={() => void perform(async () => { const current = await refresh(); await send('preview', '/preparations', {
          version: current.version, base_revision: current.base_revision, job_id: local.job, output_name: current.output_name }); })}>Проверить подготовленный снимок</button>}
      {local.preview && <div><ul>{local.preview.entities.map(row => <li key={row.name}>{row.name}, {row.type}, {
        ({ new: 'новая конфигурация', unchanged: 'содержимое совпадает', conflict: 'нужно новое имя' } as Record<string, string>)[row.state] ?? row.state}</li>)}</ul>
        {local.preview.status !== 'ready' && <p>Для изменённых конфигураций задайте новые имена в коде и выполните подготовку заново.</p>}
        <button disabled={busy || !editable || !!local.pending || local.preview.status !== 'ready'} onClick={() => void perform(() => send('adopt',
          '/preparations/' + local.preview!.request_id + '/apply', { version: local.preview!.version }))}>Принять подготовленный снимок</button></div>}
      {local.accepted && <p>Принятые конфигурации: {local.accepted.join(', ')}</p>}
      {local.pending && <button disabled={busy} onClick={() => void perform(() => send(local.pending!.action, local.pending!.path, local.pending!.body))}>Повторить неподтверждённый запрос</button>}
    </>}
    {message && <p role="status">{message}</p>}
  </section>;
}
