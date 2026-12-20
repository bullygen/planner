import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import stylesheet from './calendar-plot.css?url';

async function load() {
  // Plotly looks for this documented global stylesheet before registering its
  // own rules. Load it from the application so the existing CSP stays in force.
  const link = document.createElement('link');
  link.id = 'plotly.js-style-global';
  link.rel = 'stylesheet';
  link.href = stylesheet;
  await new Promise<void>((resolve,reject) => {
    link.onload = () => resolve();
    link.onerror = () => { link.remove(); reject(new Error(diagnosticText('1952_UI_CALENDAR_STYLE_UNAVAILABLE: Не удалось загрузить стиль календаря'))); };
    document.head.append(link);
  });
  return (await import('plotly.js-basic-dist-min')).default;
}
let engine: ReturnType<typeof load> | undefined;
export function plotEngine() {
  return engine ??= load().catch(error => { engine = undefined; throw error; });
}
