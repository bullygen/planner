import { budgetErrors, budgetFields, environmentError } from './submission.ts';
import type { Budget, EnvironmentChoice, RunOptions } from './submission.ts';

import {readableName} from '../presentation.ts';

export default function RunSettings({ options, budget, environment, disabled, onBudget, onEnvironment, requireEnvironment = false, queue='worker' }:
  { options: RunOptions | undefined; budget: Budget | null; environment: EnvironmentChoice; disabled: boolean;
    onBudget: (value: Budget) => void; onEnvironment: (value: EnvironmentChoice) => void; requireEnvironment?: boolean; queue?:'worker'|'trainer' }) {
  if (!options || !budget) return <p role="status">Загрузка политики запуска…</p>;
  const selected = environment ? environment.id + ':' + environment.revision : '';
  const choiceError = environmentError(environment, options);
  const errors = budgetErrors(budget, options.budget.limits[queue]);
  return <section className="run-settings"><p className="run-summary">{environment ? readableName(options.environments.find(row=>row.id===environment.id)?.label,'Выбранное окружение') : 'Текущее окружение '+queue}, {Number.isFinite(budget.cpu_count) ? budget.cpu_count : '—'} CPU, {Number.isFinite(budget.rss_bytes) ? budget.rss_bytes / 1024 ** 2 : '—'} MiB</p>
    <fieldset disabled={disabled}>
      <label>Вычислительное окружение<select aria-label="Вычислительное окружение" value={selected} onChange={event => {
        const row = options.environments.find(item => item.id + ':' + item.revision === event.target.value);
        onEnvironment(row ? { id: row.id, revision: row.revision, manifest_digest: row.manifest_digest } : null);
      }}><option value="">{requireEnvironment ? 'Выберите окружение с образом' : 'Текущее окружение '+queue}</option>
        {environment && !options.environments.some(row => row.id + ':' + row.revision === selected)
          && <option value={selected} disabled>Прежнее окружение недоступно</option>}
        {options.environments.map(row => <option key={row.id} value={row.id + ':' + row.revision} disabled={!row.available}>
          {readableName(row.label,'Окружение')}{row.available ? '' : row.reason === 'disabled' ? ' — отключено' : ' — исполнитель недоступен'}
        </option>)}</select></label>
      <small>Окружение и входы закрепляются при приёме заявки. Наличие пакета не подтверждает готовность научных данных.</small>
      {choiceError && <p role="alert">{choiceError}</p>}
      <div className="budget-fields">{budgetFields.map(({ key, label, scale, integer }) => <label key={key}>{label}
        <input aria-label={label} type="number" min={key === 'simulator_calls' ? 0 : undefined} step={integer && scale === 1 ? 1 : 'any'}
          value={Number.isFinite(budget[key]) ? budget[key] / scale : ''} onChange={event =>
            onBudget({ ...budget, [key]: event.target.value === '' ? NaN : Number(event.target.value) * scale })} />
        <small>Предел запроса: {options.budget.limits[queue][key] / scale}</small>
      </label>)}</div>
      {errors.length > 0 && <div role="alert">{errors.map(error => <p key={error}>{error}</p>)}</div>}
      <button onClick={() => onBudget(structuredClone(options.budget.limits[queue]))}>Взять текущие пределы</button>
      <p className="subtle">Это бюджет заявки, не резерв свободных ресурсов. Память job контролируется наблюдением дерева процессов;
        жёсткие пределы зависят от выбранного развёртывания.</p>
    </fieldset>
  </section>;
}
