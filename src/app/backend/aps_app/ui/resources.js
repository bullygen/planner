/* Общие ресурсы выполнения L1–L4. Не являются ресурсной моделью аппарата L3. */
'use strict';
const resourceRoles = {worker: 'Расчёты', trainer: 'Обучение и датасеты'};
const resourceFields = [
  {key: 'rss_bytes', label: 'Память, ГиБ', scale: 1024 ** 3, integer: true},
  {key: 'cpu_count', label: 'Число CPU', scale: 1, integer: true},
  {key: 'wall_time_s', label: 'Время выполнения, ч', scale: 3600},
  {key: 'cpu_time_s', label: 'Суммарное время CPU, ч', scale: 3600},
  {key: 'simulator_calls', label: 'Число вызовов симулятора', scale: 1, integer: true},
  {key: 'cancel_grace_s', label: 'Ожидание остановки, с', scale: 1},
];

function resourceStorageKey() { return 'aps:resources:' + state.user.username; }

function resourceSummary(budget) {
  if (!budget?.rss_bytes) return 'Бюджет старого задания: см. журнал расчёта.';
  return 'Бюджет: ' + (budget.rss_bytes / 1024 ** 3).toLocaleString('ru-RU', {maximumFractionDigits: 3}) +
    ' ГиБ · CPU: ' + (budget.cpu_count || 1) + ' · до ' +
    (budget.wall_time_s / 3600).toLocaleString('ru-RU', {maximumFractionDigits: 3}) + ' ч';
}

function resourceValue(input, field) {
  const value = input.valueAsNumber * field.scale;
  // HTML числа в ГиБ/часах переводятся в контракт bytes/seconds.
  const result = field.key === 'rss_bytes' ? Math.round(value) : value;
  return validateResourceValue(result, field);
}

function validateResourceValue(result, field) {
  if (!Number.isFinite(result) || result <= 0 || (field.integer && !Number.isSafeInteger(result)))
    throw new Error('Укажите положительное ' + (field.integer ? 'целое значение: ' : 'значение: ') + field.label);
  return result;
}

function resourceMaximum(role, field) {
  return Math.min(state.resources.policies[role][field.key], state.resources.ceilings[role][field.key] ?? Infinity);
}

function renderResourceFields(target, prefix, policies, admin) {
  const container = $(target);
  container.replaceChildren();
  for (const [role, title] of Object.entries(resourceRoles)) {
    const fieldset = node('fieldset'), caps = state.resources.ceilings[role];
    fieldset.append(node('legend', title), node('p',
      'Доступно службе: ' + (caps.rss_bytes / 1024 ** 3).toLocaleString('ru-RU', {maximumFractionDigits: 3}) +
      ' ГиБ; CPU: ' + caps.cpu_count + '.', 'muted'));
    const grid = node('div', undefined, 'resource-grid');
    for (const field of resourceFields) {
      const label = node('label', field.label), input = node('input');
      input.type = 'number'; input.required = true;
      input.id = prefix + '-' + role + '-' + field.key;
      input.min = String(field.integer ? 1 / field.scale : Number.MIN_VALUE);
      input.step = field.integer && field.scale === 1 ? '1' : 'any';
      input.value = String(policies[role][field.key] / field.scale);
      const maximum = admin ? caps[field.key] : resourceMaximum(role, field);
      if (maximum !== undefined) input.max = String(maximum / field.scale);
      input.disabled = !canWrite();
      label.append(input);
      if (!admin) label.append(node('small', 'Максимум: ' + (maximum / field.scale).toLocaleString('ru-RU', {maximumSignificantDigits: 8})));
      grid.append(label);
    }
    fieldset.append(grid); container.append(fieldset);
  }
}

async function refreshResourceSettings() {
  const settings = await api('/api/resources');
  // Не переносить выбор предыдущей учётной записи после logout/login.
  if (state.resourceOwner !== state.user.username) {
    state.resourceSelections = null; state.resourceOwner = state.user.username;
    try { state.resourceSelections = JSON.parse(localStorage.getItem(resourceStorageKey())); } catch (_) { /* Нет сохранённого выбора. */ }
  }
  const choices = {};
  for (const role of Object.keys(resourceRoles)) {
    choices[role] = {...settings.policies[role]};
    for (const field of resourceFields) {
      const value = state.resourceSelections?.[role]?.[field.key];
      if (Number.isFinite(value) && value > 0) choices[role][field.key] = value;
    }
  }
  state.resources = settings; state.resourceSelections = choices;
  renderResourceFields('job-resource-fields', 'job-resource', choices, false);
  $('job-resources-form').querySelector('button[type=submit]').disabled = !canWrite();
  $('resource-policy-panel').hidden = state.user.role !== 'admin';
  if (state.user.role === 'admin') renderResourceFields('resource-policy-fields', 'policy-resource', settings.policies, true);
  const exceeds = Object.keys(resourceRoles).some(role => resourceFields.some(f => choices[role][f.key] > resourceMaximum(role, f)));
  $('resource-selection-status').textContent = exceeds ? 'Выбранный бюджет превышает настройки или доступные ресурсы службы. Уменьшите бюджет перед запуском; исходный бюджет сохранённых заданий не меняется.' :
    'Бюджет применяется к операциям во всех разделах. Поле compute_budget в JSON операции, если задано, переопределяет соответствующие значения.';
}

function readResourceRole(prefix, role, overrides = {}) {
  const result = {};
  for (const field of resourceFields) {
    const input = $(prefix + '-' + role + '-' + field.key);
    if (Object.prototype.hasOwnProperty.call(overrides, field.key)) {
      const value = validateResourceValue(overrides[field.key], field);
      if (value > resourceMaximum(role, field))
        throw new Error('Бюджет в JSON превышает доступный максимум: ' + field.label);
      result[field.key] = value;
      continue;
    }
    if (!input.checkValidity()) {
      tab('resources'); input.reportValidity();
      throw new Error('Исправьте бюджет в разделе «Ресурсы»: ' + field.label);
    }
    result[field.key] = resourceValue(input, field);
  }
  return result;
}

function resourceAttributes(operation, attributes) {
  if (!state.resources?.heavy_operations.includes(operation)) return attributes;
  const role = operation === 'run_task' ? state.resources.task_kinds?.[attributes.task] :
    (state.resources.training_operations.includes(operation) ? 'trainer' : 'worker');
  if (!Object.prototype.hasOwnProperty.call(resourceRoles, role))
    throw new Error('Для шага не объявлена вычислительная очередь. Обновите каталог приложения.');
  const overrides = attributes.compute_budget ?? {};
  if (typeof overrides !== 'object' || Array.isArray(overrides) ||
      Object.keys(overrides).some(key => !resourceFields.some(field => field.key === key)))
    throw new Error('compute_budget в JSON должен быть объектом с известными полями бюджета.');
  const budget = readResourceRole('job-resource', role, overrides);
  state.resourceSelections[role] = budget;
  return {...attributes, compute_budget: budget};
}

document.addEventListener('DOMContentLoaded', () => {
  $('refresh-resources').addEventListener('click', guard(refreshResourceSettings));
  $('job-resources-form').addEventListener('submit', guard(async event => {
    event.preventDefault();
    const choices = Object.fromEntries(Object.keys(resourceRoles).map(role => [role, readResourceRole('job-resource', role)]));
    localStorage.setItem(resourceStorageKey(), JSON.stringify(choices));
    state.resourceSelections = choices;
    $('resource-selection-status').textContent = 'Бюджет сохранён для новых заданий в этом браузере.';
  }));
  $('resource-policy-form').addEventListener('submit', guard(async event => {
    event.preventDefault();
    const policies = Object.fromEntries(Object.keys(resourceRoles).map(role => [role, readResourceRole('policy-resource', role)]));
    await api('/api/admin/resources', {method: 'PUT', json: {policies, revision: state.resources.revision}});
    await refreshResourceSettings();
    notify('Серверные настройки ресурсов сохранены.');
  }));
});
