// Offline edition of the same manuals and tutorial sources served in Knowledge.
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, readdirSync, unlinkSync, writeFileSync } from 'node:fs';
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
  ['Сценарии', 'guide/scenarios.html', 'Снимки конструктора по сохранённым ревизиям.'],
  ['Сборки и проверки', 'guide/artifacts.html', 'Установочные пакеты и локальные протоколы.'],
];
if (portable) chapters.splice(3);
function page(file, title, body, active = '') {
  if (portable && ['guide/scenarios.html', 'guide/artifacts.html'].includes(file)) return;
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
page('index.html', 'Документация APS', '<h1>Документация APS</h1><h2>Руководства</h2><div class="cards">' + cards.slice(0, 3).join('') +
  '</div>' + (portable ? '' : '<h2>Результаты этой сборки</h2><div class="cards">' + cards.slice(3).join('') + '</div>'));
const gallery = 'guide/scenarios.html', scenarioRoot = path.join(build, 'reports/scenarios');
let cases = 0, body = '<h1>Сценарии в конструкторе</h1>';
if (!portable && existsSync(scenarioRoot)) for (const group of readdirSync(scenarioRoot, { withFileTypes: true }).filter(d => d.isDirectory()).sort((a,b) => a.name.localeCompare(b.name))) {
  for (const variant of readdirSync(path.join(scenarioRoot, group.name), { withFileTypes: true }).filter(d => d.isDirectory()).sort((a,b) => a.name.localeCompare(b.name))) {
    const base = 'reports/scenarios/' + group.name + '/' + variant.name, receipt = base + '/receipt.json';
    if (!existsSync(path.join(build, receipt))) continue;
    const row = read(path.join(build, receipt));
    body += '<section><h2>' + esc(group.name + ' · ' + row.title) + '</h2><p>' + esc(row.branch) + ' / <code>' + esc(row.graph ?? row.source_object ?? '') +
      '</code> · <a href="' + rel(gallery, receipt) + '">Паспорт версии</a></p><div class="gallery">';
    for (const image of row.images) {
      if (path.basename(image.file) !== image.file) throw Error('Invalid image filename');
      const dest = base + '/' + image.file;
      if (createHash('sha256').update(readFileSync(path.join(build, dest))).digest('hex') !== image.sha256) throw Error('Changed image: ' + dest);
      const url = esc(rel(gallery, dest));
      body += '<a href="' + url + '"><img loading="lazy" src="' + url + '" alt="' + esc(image.caption) + '"><span>' + esc(image.caption) + '</span></a>';
    }
    body += '</div></section>'; cases++;
  }
}
page(gallery, 'Сценарии', body + (cases ? '' : '<p>Снимки принятых ревизий пока не добавлены.</p>'), 'Сценарии');
const artifacts = 'guide/artifacts.html', catalogue = path.join(build, 'reports/catalogue.json');
body = '<h1>Сборки и проверки</h1>';
if (!portable && existsSync(catalogue)) for (const section of read(catalogue)) {
  body += '<h2>' + esc(section.title) + '</h2><ul>';
  for (const item of section.items) {
    if (path.isAbsolute(item.file) || item.file.split('/').includes('..') || !existsSync(path.join(build, item.file))) throw Error('Missing artifact: ' + item.file);
    body += '<li><a href="' + esc(rel(artifacts, item.file)) + '">' + esc(item.title) + '</a></li>';
  }
  body += '</ul>';
} else body += '<p>Пакеты и протоколы этого checkout пока не зарегистрированы.</p>';
page(artifacts, 'Сборки и проверки', body, 'Сборки и проверки');
if (!portable) save('README.md', '# Локальная документация APS\n\nОткройте [главную страницу](index.html) в браузере.\n\n' +
  chapters.map(([name, dest, detail]) => '- [' + name + '](' + dest + ') — ' + detail).join('\n') +
  '\n\nКниги и исходники находятся в guide, снимки и их квитанции в reports/scenarios, оригиналы протоколов в verification. Инструменты сборки находятся в tools, native-зависимости в dependencies.\n');
// Retire only pages from our previous edition with their original contents.
for (const [file, digest] of Object.entries(previous)) {
  if (!file.startsWith('guide/') || path.posix.normalize(file) !== file || Object.hasOwn(generated, file)) continue;
  const dest = path.join(build, file);
  if (existsSync(dest) && createHash('sha256').update(readFileSync(dest)).digest('hex') === digest) unlinkSync(dest);
}
writeFileSync(inventory, JSON.stringify(generated, null, 2) + '\n');
console.log(JSON.stringify({ entries: ids.size, tutorial_sources: manifest.entries.filter(e => e.kind === 'tutorial').length, scenario_revisions: cases, reference_digest: manifest.digest }));
