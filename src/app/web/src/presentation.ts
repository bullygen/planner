import {readableName} from '../../ide_extension/presentation.cjs';
export {readableName, technicalField, shownJson} from '../../ide_extension/presentation.cjs';

export function inputFilename(name: string) {
  return name.split('/').map(part => part.split('.').map(word => word ? readableName(word, 'Данные') : '').join('.')).join('/');
}

export function projectTitles<T extends {title: string}>(projects: T[]) {
  const used = new Set<string>();
  return projects.map(project => {
    const base = readableName(project.title, 'Проект');
    let title = base;
    for (let number = 2; used.has(title); number++) title = base + ' (' + number + ')';
    used.add(title);
    return {...project, title};
  });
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
