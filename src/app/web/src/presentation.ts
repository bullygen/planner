import type {RJSFSchema} from '@rjsf/utils';
import type {Edge, Node} from '@xyflow/react';
import {distinctTitles, readableName} from '../../ide_extension/presentation.cjs';
export {diagnosticText, distinctTitles, projectLabels, readableName, technicalField, shownJson} from '../../ide_extension/presentation.cjs';

export function stepLabel(id: unknown, fallback = 'Шаг') {
  const match = typeof id === 'string' && /^@?step_([1-9]\d*)$/.exec(id);
  return match ? 'Шаг ' + match[1] : readableName(id, fallback);
}

export function boardEdges(nodes: Node[], edges: Edge[]) {
  const names = new Map(nodes.map(node => [node.id, readableName(node.data.label, 'Объект').replace(/\s+/g, ' ')]));
  const visible = edges.filter(edge => names.has(edge.source) && names.has(edge.target));
  for (const edge of visible) {
    const ends = names.get(edge.source) + ' и ' + names.get(edge.target);
    edge.ariaLabel ??= [ends, readableName(edge.label, '')].filter(Boolean).join(', ');
  }
  return visible;
}

export function inputFilename(name: string) {
  return name.split('/').map(part => part.split('.').map(word => word ? readableName(word, 'Данные') : '').join('.')).join('/');
}

export function fileChoices<T extends {filename: string}>(files: T[]) {
  return distinctTitles(files.map(file => ({...file, title: inputFilename(file.filename)})), 'Данные');
}

export function runTitle({operation, object_name}: {operation: string; object_name: string}) {
  if (object_name === 'workflow') {
    if (operation === 'run_pipeline') return 'Расчёт';
    if (operation === 'run_training_pipeline') return 'Обучение';
  }
  return readableName(object_name, 'Задание');
}

const planStates = new Map([
  ['DRAFT', 'Черновик'], ['FEASIBLE', 'План допустим'], ['INFEASIBLE', 'План недопустим'],
  ['PARTIAL', 'Неполный план'], ['TIMEOUT', 'Время поиска истекло'],
]);

export function planStatus(status: string | null) {
  return planStates.get(status ?? '') ?? readableName(status, 'Без оценки');
}

export function schedulerTitle(engine: string | null) {
  if (engine === 'system_gds') return 'GDS для системы';
  return engine === 'gds' ? 'GDS' : readableName(engine, 'Планировщик не указан');
}

export function searchStop(reason: string) {
  switch (reason) {
    case 'physical_check_budget': return 'Исчерпан бюджет физических проверок';
    case 'empty_required_domain': return 'Для обязательной цели нет допустимого времени начала';
    case 'block_placement_rejected': return 'Размещение блока отклонено';
    case 'gds_finished_without_feasible': return 'GDS завершил поиск без допустимого плана';
    case 'gds_finished': return 'GDS завершил поиск';
    default: return readableName(reason, 'Поиск остановлен');
  }
}

export function solverTitles(keys: string[], field?: Pick<RJSFSchema, 'oneOf'> | boolean) {
  const names = new Map([['scipy.optimize.linear_sum_assignment', 'Линейное назначение SciPy']]);
  if (field && typeof field === 'object') {
    for (const option of field.oneOf ?? []) {
      if (typeof option === 'object' && typeof option.const === 'string' && option.title)
        names.set(option.const, option.title);
    }
  }
  const methods = [...new Set(keys)].map(key => ({key, title: names.get(key) ?? key}));
  return new Map(distinctTitles(methods, 'Внешний алгоритм').map(({key, title}) => [key, title]));
}

export function when(value: string | number | undefined) {
  if (!value) return '';
  const date = new Date(typeof value === 'number' ? value * 1000 : value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('ru-RU');
}

export function downloadText(name:string, value:string, type='text/plain;charset=utf-8') {
  const url=URL.createObjectURL(new Blob([value],{type}));
  const link=document.createElement('a');
  link.href=url;
  link.download=name;
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
