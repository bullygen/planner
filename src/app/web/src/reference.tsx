import { useEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import rehypeSlug from 'rehype-slug';
import { projectUrl, request } from './api.ts';

export type ReferenceTarget = { id: string; fragment?: string };
type ReferenceEntry = { id: string; title: string; kind: string; book: string; sha256: string; size_bytes: number };
type ReferenceLink = { kind: 'reference' | 'external' | 'unavailable'; id?: string; fragment?: string; href?: string };
type ReferenceDocument = ReferenceEntry & { content: string; description: string; imports: string[];
  snapshot: string; source_commit: string | null; planner_version: string; execution_status: string; links: Record<string, ReferenceLink> };

export function ReferenceNavigation({ project, query, onSelect }: {
  project: string; query: string; onSelect: (target: ReferenceTarget) => void;
}) {
  const result = useQuery({ queryKey: ['reference-search', project, query], enabled: query.length >= 2,
    queryFn: () => request<{ entries: ReferenceEntry[]; total: number }>(projectUrl(project) + '/reference?limit=30&query=' + encodeURIComponent(query)) });
  return <section className="reference-navigation"><h3>Руководства и примеры</h3>
    <button onClick={() => onSelect({ id: 'docs/planner/README.md' })}>Руководство planner</button>
    <button onClick={() => onSelect({ id: 'docs/planner/TUTORIALS.md' })}>Туториалы planner</button>
    <button onClick={() => onSelect({ id: 'docs/app/README.md' })}>Руководство приложения</button>
    {query.length >= 2 && <>
      {result.error && <p role="alert">{String(result.error)}</p>}
      {result.data && <small>В руководствах и исходниках: {result.data.total}</small>}
      <ul>{result.data?.entries.map(row => <li key={row.id}><button onClick={() => onSelect({ id: row.id })}>
        {row.title}<small>{row.book} · {row.id}</small></button></li>)}</ul>
    </>}
  </section>;
}

export function ReferenceReader({ project, target, onSelect, onClose }: {
  project: string; target: ReferenceTarget; onSelect: (target: ReferenceTarget) => void; onClose: () => void;
}) {
  const root = useRef<HTMLElement>(null);
  const document = useQuery({ queryKey: ['reference-document', project, target.id],
    queryFn: () => request<ReferenceDocument>(projectUrl(project) + '/reference/document?id=' + encodeURIComponent(target.id)) });
  useEffect(() => {
    if (!document.data) return;
    const timer = setTimeout(() => {
      if (!target.fragment) { root.current?.scrollTo({ top: 0 }); return; }
      const element = window.document.getElementById('reference-' + target.fragment);
      if (element && root.current?.contains(element)) element.scrollIntoView();
    }, 0);
    return () => clearTimeout(timer);
  }, [document.data, target.id, target.fragment]);
  if (document.error) return <section className="knowledge-article"><button onClick={onClose}>К статьям проекта</button>
    <p role="alert">{String(document.error)}</p></section>;
  if (!document.data) return <section className="knowledge-article"><p role="status">Загрузка руководства…</p></section>;
  const value = document.data;
  const download = projectUrl(project) + '/reference/download?id=' + encodeURIComponent(value.id) + '&snapshot=' + value.snapshot;
  return <section className="knowledge-article reference-reader" ref={root} aria-label="Руководство библиотеки">
    <div className="reference-toolbar"><button onClick={onClose}>К статьям проекта</button>
      <a href={download}>Скачать исходник</a></div>
    <p className="subtle">{value.id} · установленный planner {value.planner_version}</p>
    {value.kind === 'markdown' ? <div className="markdown-preview"><Markdown skipHtml
      remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[[rehypeSlug, { prefix: 'reference-' }], [rehypeKatex, { output: 'mathml' }]]}
      components={{ a: ({ href, children, ...props }) => {
        const link = href ? value.links[href] : undefined;
        if (link?.kind === 'reference' && link.id) return <a {...props} href={'#' + (link.fragment ?? '')}
          onClick={event => { event.preventDefault(); onSelect({ id: link.id!, fragment: link.fragment }); }}>{children}</a>;
        if (link?.kind === 'unavailable') return <span className="unbundled-reference" title={'Источник вне этой поставки: ' + (link.id ?? link.href)}>{children} ↗</span>;
        if (href?.startsWith('#')) return <a {...props} href={'#reference-' + href.slice(1)}>{children}</a>;
        return <a {...props} href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
      } }}>{value.content}</Markdown></div> : <>
      <h1>{value.title}</h1>
      {value.kind === 'tutorial' && <><p>Полный исходник пользовательской программы. Чтение и скачивание не выполняют расчёт.</p>
        <details><summary>Зависимости, указанные в исходнике</summary><p>{value.imports.join(', ')}</p>
          <p>Наличие пакетов, внешних данных и научная готовность проверяются для выбранного окружения запуска.</p></details></>}
      <pre className="reference-code" data-testid="reference-code"><code>{value.content}</code></pre>
    </>}
    <details className="reference-version"><summary>Версия и происхождение</summary>
      <p>SHA-256 файла: <code>{value.sha256}</code></p><p>Снимок руководства: <code>{value.snapshot}</code></p>
      {value.source_commit && <p>Исходный commit: <code>{value.source_commit}</code></p>}
      <p>Эта страница не является протоколом исполнения примера или научной приёмкой.</p>
    </details>
  </section>;
}
