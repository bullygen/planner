import type {RJSFSchema} from '@rjsf/utils';
import type {Edge, Node} from '@xyflow/react';
import {distinctTitles, readableName} from '../../ide_extension/presentation.cjs';
export {distinctTitles, projectLabels, readableName, technicalField, shownJson} from '../../ide_extension/presentation.cjs';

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
