// Offline edition of the same manuals and tutorial sources served in Knowledge.
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, unlinkSync, writeFileSync } from 'node:fs';
import { createElement as h } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import Markdown from 'react-markdown';
import gfm from 'remark-gfm';
import math from 'remark-math';
import katex from 'rehype-katex';
import slug from 'rehype-slug';

const root = fileURLToPath(new URL('../../../', import.meta.url));
const portable = process.argv[2] === '--portable';
if (process.argv.length !== (portable ? 4 : 2)) throw Error('build-guide.mjs [--portable OUTPUT]');
const build = portable ? path.resolve(process.argv[3]) : path.join(root, 'build');
const bundle = path.join(root, 'src/app/backend/aps_app/reference_data');
const read = name => JSON.parse(readFileSync(name, 'utf8'));
const manifest = read(path.join(bundle, 'manifest.json'));
const inventory = path.join(build, 'guide/.generated.json');
const previous = existsSync(inventory) ? read(inventory) : {};
const generated = Object.create(null);
const ids = new Set(manifest.entries.map(entry => entry.id));
const route = id => 'guide/' + id.replace(/(^|\/)README\.md$/, '$1index.html').replace(/\.md$/, '.html').replace(/\.py$/, '.py.html');
const rel = (from, to) => path.posix.relative(path.posix.dirname(from), to);
const esc = value => String(value).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
function save(file, content) {
  const dest = path.join(build, file);
  mkdirSync(path.dirname(dest), { recursive: true }); writeFileSync(dest, content);
  if (file.startsWith('guide/')) generated[file] = createHash('sha256').update(content).digest('hex');
}
const chapters = [
  ['Приложение', route('docs/app/README.md'), 'Проекты, конструктор, код и эксплуатация сервера.'],
  ['Библиотека planner', route('docs/planner/README.md'), 'Физические модели, уровни L1–L5 и Python API.'],
  ['Туториалы', route('docs/planner/TUTORIALS.md'), 'Программы с исходниками для собственного опыта.'],
];
function page(file, title, body, active = '') {
  const link = (name, dest) => '<a' + (name === active ? ' aria-current="page"' : '') + ' href="' + esc(rel(file, dest)) + '">' + esc(name) + '</a>';
  const sidebar = chapters.map(([name, dest]) => link(name, dest)).join('');
  save(file, '<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>' +
    esc(title) + ' · APS</title><link rel="stylesheet" href="' + rel(file, 'guide/style.css') + '"><header>' +
    link('APS / Документация', 'index.html') + '</header><div class="layout"><nav aria-label="Разделы">' + sidebar +
    '</nav><main>' + body + '</main></div></html>');
}
save('guide/style.css', readFileSync(new URL('./guide.css', import.meta.url)));
for (const entry of manifest.entries) {
  const file = route(entry.id), bytes = readFileSync(path.join(bundle, entry.payload));
  if (createHash('sha256').update(bytes).digest('hex') !== entry.sha256) throw Error('Changed source: ' + entry.id);
  const content = bytes.toString('utf8');
  let body;
  if (entry.kind === 'tutorial') {
    save('guide/' + entry.id, bytes);
    body = '<h1>' + esc(entry.title) + '</h1><p><a download href="' + esc(path.basename(entry.id)) + '">Скачать исходный Python</a></p><pre><code>' + esc(content) + '</code></pre>';
  } else {
    body = renderToStaticMarkup(h(Markdown, {
      remarkPlugins: [gfm, math], rehypePlugins: [slug, [katex, { output: 'mathml' }]],
      components: { a({ href, children }) {
        const target = entry.links[href] ?? entry.links[decodeURI(href ?? '')];
        if (target?.kind === 'external') return h('a', { href: target.href }, children);
        if (target && ids.has(target.id)) return h('a', { href: rel(file, route(target.id)) + (target.fragment ? '#' + encodeURIComponent(target.fragment) : '') }, children);
        if (href?.startsWith('#')) return h('a', { href }, children);
        if (!portable && target?.id && /^(?:src\/planner|docs\/(?:planner|app)|scripts)\//.test(target.id) && existsSync(path.join(root, target.id))) {
          return h('a', { href: rel(file, '../' + target.id), title: 'Файл в репозитории APS' }, children);
        }
        // Links to runtime data stay outside the portable book.
        return h('span', { title: target?.id ?? href }, children);
      } },
    }, content));
  }
  page(file, entry.title, body, entry.book === 'planner' ? 'Библиотека planner' : entry.book === 'tutorials' ? 'Туториалы' : 'Приложение');
}
const cards = chapters.map(([name, dest, detail]) => '<a class="card" href="' + esc(dest) + '"><strong>' + esc(name) + '</strong><span>' + esc(detail) + '</span></a>');
page('index.html', 'Документация APS', '<h1>Документация APS</h1><div class="cards">' + cards.join('') + '</div>');
// Retire only pages from our previous edition with their original contents.
for (const [file, digest] of Object.entries(previous)) {
  if (!file.startsWith('guide/') || path.posix.normalize(file) !== file || Object.hasOwn(generated, file)) continue;
  const dest = path.join(build, file);
  if (existsSync(dest) && createHash('sha256').update(readFileSync(dest)).digest('hex') === digest) unlinkSync(dest);
}
writeFileSync(inventory, JSON.stringify(generated, null, 2) + '\n');
console.log(JSON.stringify({ entries: ids.size, tutorial_sources: manifest.entries.filter(e => e.kind === 'tutorial').length, reference_digest: manifest.digest }));
