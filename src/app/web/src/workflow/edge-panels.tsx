import { useEffect, useRef, useState } from 'react';
import type { CSSProperties, PointerEvent, ReactNode } from 'react';

export type EdgePanel = 'palette' | 'inspector' | 'run' | 'execution' | 'agent' | 'git';
const labels: Record<EdgePanel, string> = { palette: 'Объекты', inspector: 'Настройки', run: 'Запуск', execution: 'Выполнение', git: 'Git и ветви', agent: 'Агент' };
const paths: Record<EdgePanel, string> = {
  palette: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  inspector: 'M4 6h16M4 12h16M4 18h16M8 3v6M16 9v6M10 15v6',
  git: 'M6 3a3 3 0 1 1 0 6a3 3 0 1 1 0-6M6 15a3 3 0 1 1 0 6a3 3 0 1 1 0-6M18 3a3 3 0 1 1 0 6a3 3 0 1 1 0-6M6 9v6M18 9v1a3 3 0 0 1-3 3h-5a4 4 0 0 0-4 3',
  agent: 'M3 4h18v12H11l-5 4v-4H3zM7 8h10M7 12h6',
  run: 'M7 3l14 9-14 9z', execution: 'M3 4h18v16H3zM7 8l3 4-3 4M13 16h5',
};
type Preferences = Record<EdgePanel, { size: number; pinned: boolean }>;
const defaults: Preferences = { palette: { size: 640, pinned: false }, inspector: { size: 520, pinned: false },
  run: { size: 520, pinned: false }, execution: { size: 320, pinned: false }, git: { size: 440, pinned: false }, agent: { size: 450, pinned: false } };

export default function EdgePanels({ active, visited, onChange, panels, canvas, status, storageKey }:
  { active: EdgePanel | null; visited: EdgePanel[]; onChange: (panel: EdgePanel | null) => void;
    panels: Partial<Record<EdgePanel, ReactNode>>; canvas: ReactNode; status?: string; storageKey: string }) {
  const host = useRef<HTMLDivElement>(null);
  const launchers = useRef<Partial<Record<EdgePanel, HTMLButtonElement | null>>>({});
  const drawers = useRef<Partial<Record<EdgePanel, HTMLElement | null>>>({});
  const [preferences, setPreferences] = useState<Preferences>(() => {
    try {
      const saved = JSON.parse(sessionStorage.getItem(storageKey) ?? '{}');
      return Object.fromEntries(Object.entries(defaults).map(([id, value]) => [id,
        Number.isFinite(saved[id]?.size) && saved[id].size >= 160 && saved[id].size <= 1600 && typeof saved[id].pinned === 'boolean' ? saved[id] : value])) as Preferences;
    } catch { return defaults; }
  });
  useEffect(() => { try { sessionStorage.setItem(storageKey, JSON.stringify(preferences)); } catch { /* Layout is optional; data drafts are stored separately. */ } }, [storageKey, preferences]);
  function close() { onChange(null); if (active) launchers.current[active]?.focus(); }
  useEffect(() => {
    if (!active) return;
    drawers.current[active]?.querySelector<HTMLButtonElement>('.window-close')?.focus();
    const escape = (event: KeyboardEvent) => { if (event.key === 'Escape') { event.preventDefault(); onChange(null); launchers.current[active]?.focus(); } };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [active, onChange]);
  function resize(id: EdgePanel, value: number) {
    const box = host.current?.getBoundingClientRect();
    if (!box) return;
    const maximum = id === 'execution' ? Math.max(160, box.height - 80) : Math.max(300, box.width - 100);
    const size = Math.round(Math.min(maximum, Math.max(id === 'execution' ? 160 : 300, value)));
    setPreferences(previous => ({ ...previous, [id]: { ...previous[id], size } }));
  }
  function move(event: PointerEvent<HTMLDivElement>, id: EdgePanel) {
    if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
    const box = host.current!.getBoundingClientRect();
    resize(id, id === 'execution' ? box.bottom - event.clientY : id === 'palette' ? event.clientX - box.left - 46 : box.right - event.clientX);
  }
  const current = active ? preferences[active] : defaults.palette;
  const side = active === 'palette' ? 'left' : active === 'execution' ? 'bottom' : 'right';
  return <div ref={host} className="workbench-windows" data-side={active ? side : 'none'} data-pinned={!!active && current.pinned}
    style={{ '--window-size': current.size + 'px' } as CSSProperties}>
    <nav className="activity-strip" role="tablist" aria-label="Панели рабочей области" aria-orientation="vertical">
      {(Object.keys(panels) as EdgePanel[]).map(id => <button key={id} ref={element => { launchers.current[id] = element; }}
        className="activity-tab" role="tab" title={labels[id]} aria-label={labels[id]} aria-controls={'edge-' + id} aria-selected={active === id}
        onClick={() => onChange(active === id ? null : id)}>
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d={paths[id]} /></svg>
        {id === 'execution' && status && <span className="activity-status" aria-hidden="true" title={status} />}
      </button>)}
    </nav>
    <div className="window-editor">{canvas}</div>
    {visited.filter(id => Object.hasOwn(panels, id)).map(id => <aside key={id} ref={element => { drawers.current[id] = element; }} id={'edge-' + id}
      className={'window-panel window-panel-' + id} hidden={active !== id} role="tabpanel" aria-labelledby={'window-title-' + id}>
      <header className="window-tab-strip"><h2 id={'window-title-' + id}>{labels[id]}</h2><div className="window-actions">
        <button aria-label={preferences[id].pinned ? 'Открепить панель' : 'Закрепить панель'} aria-pressed={preferences[id].pinned}
          title={preferences[id].pinned ? 'Показывать поверх доски' : 'Закрепить рядом с доской'}
          onClick={() => setPreferences(previous => ({ ...previous, [id]: { ...previous[id], pinned: !previous[id].pinned } }))}>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 3h8l-1 6 4 4H5l4-4zM12 13v8" /></svg>
        </button>
        <button className="window-close" aria-label={'Скрыть панель: ' + labels[id]} title="Скрыть панель (Esc)" onClick={close}>×</button>
      </div></header>
      <div className="window-content">{panels[id]}</div>
      <div className={'window-resizer window-resizer-' + id} role="separator" tabIndex={0}
        aria-label={'Размер панели: ' + labels[id]} aria-orientation={id === 'execution' ? 'horizontal' : 'vertical'} aria-valuenow={preferences[id].size}
        onPointerDown={event => { event.currentTarget.setPointerCapture(event.pointerId); event.preventDefault(); }} onPointerMove={event => move(event, id)}
        onPointerUp={event => { event.currentTarget.releasePointerCapture(event.pointerId); }}
        onKeyDown={event => { if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) {
          event.preventDefault(); const direction = (id === 'palette' ? event.key === 'ArrowRight' : id === 'execution' ? event.key === 'ArrowUp' : event.key === 'ArrowLeft') ? 1 : -1;
          resize(id, preferences[id].size + direction * (event.shiftKey ? 64 : 24));
        } }} />
    </aside>)}
  </div>;
}
