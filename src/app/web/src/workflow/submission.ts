import {diagnosticText} from '../../../ide_extension/presentation.cjs';
export type Budget = { wall_time_s: number; cpu_time_s: number; rss_bytes: number; cpu_count: number;
  simulator_calls: number; cancel_grace_s: number };
export type EnvironmentChoice = { id: string; revision: number; manifest_digest: string } | null;
export type TrainerPool = 'unconfigured'|'configured'|'no_match';
export type RunOptions = { budget: { limits: { worker: Budget; trainer: Budget }; revision: string; enforcement: Record<string, string> };
  environments: { id: string; revision: number; label: string; enabled: boolean; manifest_digest: string;
    container_image?: boolean; trainer_pool?: TrainerPool;
    available: boolean; reason: string | null; engine_digest: string; catalog_digest: string; scientific_readiness: string }[];
  current: { script_sandbox?:boolean; trainer_pool?: TrainerPool; engine_digest: string; catalog_digest: string; delivery: string; scientific_readiness: string }; execution: string };
export type Submission = { key: string; createdAt: number; body: { revision: string; operation: 'run_pipeline'|'run_training_pipeline'; object_name: string;
  attributes: { bindings: Record<string, string>; compute_budget: Budget }; environment?: { id: string; revision: number } } };

export const budgetFields = [
  { key: 'wall_time_s', label: 'Время задания, с', scale: 1, integer: false },
  { key: 'cpu_time_s', label: 'Процессорное время, с', scale: 1, integer: false },
  { key: 'rss_bytes', label: 'Память, MiB', scale: 1024 ** 2, integer: true },
  { key: 'cpu_count', label: 'Число CPU', scale: 1, integer: true },
  { key: 'simulator_calls', label: 'Вызовы симулятора', scale: 1, integer: true },
  { key: 'cancel_grace_s', label: 'Ожидание остановки, с', scale: 1, integer: false },
] as const;

export function budgetErrors(budget: Budget | null, limits: Budget) {
  if (!budget) return [diagnosticText('1950_UI_BUDGET_REQUIRED: Бюджет ещё не выбран')];
  return budgetFields.flatMap(({ key, label, integer }) => {
    const value = budget[key];
    if (!Number.isFinite(value) || value < 0 || (value === 0 && key !== 'simulator_calls') || (integer && !Number.isInteger(value))) {
      return [diagnosticText('0213_COMPUTE_BUDGET_INVALID: ' + label + ': нужно допустимое ') + (integer ? 'целое число' : 'число')];
    }
    return value > limits[key] ? [diagnosticText('1949_UI_BUDGET_EXCEEDED: ' + label + ': превышен текущий серверный предел')] : [];
  });
}

export function environmentError(choice: EnvironmentChoice, options: RunOptions) {
  if (!choice) return null;
  const row = options.environments.find(item => item.id === choice.id);
  if (!row || row.revision !== choice.revision || row.manifest_digest !== choice.manifest_digest) return diagnosticText('0386_ENVIRONMENT_REVISION_CONFLICT: Окружение изменилось. Выберите его заново.');
  return row.available ? null : row.reason === 'disabled' ? diagnosticText('0378_ENVIRONMENT_DISABLED: Окружение отключено администратором.') : diagnosticText('1979_UI_ENVIRONMENT_WORKER_MISSING: Для этого окружения ещё нет подходящего исполнителя.');
}

// null uses the server sandbox. undefined means no eligible execution environment.
export function comparisonEnvironment(options:RunOptions|undefined,choice:EnvironmentChoice) {
  if(!options)return undefined;
  const sandbox=options.current.script_sandbox;
  if(sandbox && !choice)return null;
  const env=options.environments.find(e=>e.available && (sandbox || e.container_image) &&
    (!choice || choice.id===e.id && choice.revision===e.revision && choice.manifest_digest===e.manifest_digest));
  return env && {id:env.id,revision:env.revision};
}

export function snapshotSubmission(key: string, saved: { revision: string; name: string }, bindings: Record<string, string>,
  budget: Budget, environment: EnvironmentChoice, queue:'worker'|'trainer'='worker'): Submission {
  return structuredClone({ key, createdAt: Date.now(), body: { revision: saved.revision, operation: queue==='trainer'?'run_training_pipeline':'run_pipeline', object_name: saved.name,
    attributes: { bindings, compute_budget: budget }, ...(environment ? { environment: { id: environment.id, revision: environment.revision } } : {}) } });
}

// Transport receipts, not credentials or a second execution queue. The server
// owns acceptance/idempotency and checks membership again on every request.
export const submissionPrefix = (user: string, project: string, branch: string) =>
  `aps-submission:${encodeURIComponent(user)}:${encodeURIComponent(project)}:${encodeURIComponent(branch)}:`;

export function pendingSubmissions(storage: Storage, prefix: string): Submission[] {
  const result: Submission[] = [];
  for (let index = 0; index < storage.length; index++) {
    const key = storage.key(index);
    if (!key?.startsWith(prefix)) continue;
    try {
      const value = JSON.parse(storage.getItem(key)!);
      if (typeof value.key === 'string' && key === prefix + value.key && Number.isFinite(value.createdAt)
          && typeof value.body?.revision === 'string' && ['run_pipeline','run_training_pipeline'].includes(value.body.operation)
          && typeof value.body.object_name === 'string' && value.body.attributes?.bindings && value.body.attributes.compute_budget) result.push(value);
    } catch { /* Malformed local storage must never submit code or execute a request. */ }
  }
  return result.sort((a, b) => b.createdAt - a.createdAt);
}

export function persistSubmission(storage: Storage, prefix: string, submission: Submission) {
  const key = prefix + submission.key;
  const existing = storage.getItem(key);
  const serialized = JSON.stringify(submission);
  if (existing !== null && existing !== serialized) throw new Error(diagnosticText('2181_UI_SUBMISSION_FROZEN: Нельзя менять уже подготовленную заявку'));
  storage.setItem(key, serialized); // A quota/storage failure prevents dispatch.
}
