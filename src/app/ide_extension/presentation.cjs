const parameterActions = {
  parameter_passport: 'Задать параметры модели',
  capture_parameter_passport: 'Сохранить параметры модели',
  parameter_passport_view: 'Показать параметры модели',
};

/** Keep machine identities in option values, requests and downloads. */
function readableName(value, fallback = 'Сохранено') {
  const original = String(value ?? '').trim();
  const clean = original.replace(/\b(capture_parameter_passport|parameter_passport_view|parameter_passport)(?:_(\d+))?\b/g,
    (_, action, index) => parameterActions[action] + (index ? ' ' + index : ''))
    .replace(/\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b/gi, '')
    .replace(/\s+\u00b7\s+/g, ', ')
    .replace(/(?<![a-z0-9.])(?:sha256:|aps_|u:)?[0-9a-f]{32,64}(?![a-z0-9.])/gi, '')
    .replace(/(?:[_-][0-9a-f]{8,31})+(?=$|[\s.,)/])/gi,'')
    .replace(/(?<![a-z0-9.])[0-9a-f]{16,31}(?![a-z0-9.])/gi,'')
    .replace(/(?<![a-z0-9.])[0-9a-f]{8,15}(?![a-z0-9.])/gi, token => /[a-f]/i.test(token) ? '' : token)
    .replace(/[\s:\u00b7_-]+$/, '').trim();
  return clean || fallback;
}
function distinctTitles(items, fallback = 'Проект') {
  const used = new Set();
  return items.map(item => {
    const base = readableName(item.title, fallback);
    let title = base;
    for (let number = 2; used.has(title); number++) title = base + ' (' + number + ')';
    used.add(title);
    return {...item, title};
  });
}

// Edited models can branch from the same input or continue a chain of copies.
// Count them across the project, not just the objects visible in one selector.
function projectLabels(items = {}, draft) {
  const names = Object.keys(items);
  if (draft && !Object.hasOwn(items, draft)) names.push(draft);
  const roots = new Map(), counts = new Map();
  const entries = names.sort().map(name => {
    const parent = name.replace(/_copy(?:_\d+)?$/, '');
    const root = roots.get(parent) ?? name;
    roots.set(name, root);
    const number = (counts.get(root) ?? -1) + 1;
    counts.set(root, number);
    const title = readableName(root, 'Объект') + (number ? ', копия ' + number : '');
    return {name,title};
  });
  const titles = new Map(distinctTitles(entries).map(({name,title}) => [name,title]));
  return (name, fallback = 'Объект') => titles.get(name) ?? readableName(name, fallback);
}

function technicalField(key) {
  return /(?:sha(?:1|256|512)|digest|fingerprint|(?:^|_)hash(?:$|_)|(?:^|_)(?:commit|revision|version)(?:s?$|_id$)|passport(?:$|_)|^(?:payload_refs|isactive|format_id|schema_id|data_schema|published_versions|version_policy|idempotency_key|job_id|workspace_id|request_key)$)/i.test(key);
}
function shownJson(value) {
  return JSON.stringify(value, (_key, item) => {
    if (typeof item === 'string') return readableName(item, item === '' ? '' : 'Сохранено');
    if (!item || typeof item !== 'object' || Array.isArray(item)) return item;
    const clean=Object.create(null);
    for (const [key,val] of Object.entries(item)) {
      if (technicalField(key)) continue;
      const label=readableName(key,'Запись');
      let name=label, ordinal=1;
      while(Object.hasOwn(clean,name)) name=label+' '+ ++ordinal;
      clean[name]=key==='required' && item.properties && Array.isArray(val)
        ? val.filter(field=>typeof field!=='string' || !technicalField(field)) : val;
    }
    return clean;
  },2);
}

// Keep the full code in receipts and logs, with only its number before the visible explanation.
function diagnosticText(text, source) {
  const code = typeof source === 'string' ? source : source?.body?.code ?? source?.body?.error_code;
  const number = /^(\d{4})_[A-Z][A-Z0-9_]*$/.exec(code)?.[1];
  if (number && text !== code) return '[' + number + '] ' + text.replace(/^(?:\d{4}_[A-Z0-9_]+: |\[\d{4}\] )/, '');
  return text.replace(/\b(\d{4})_[A-Z][A-Z0-9_]*: /g, '[$1] ');
}

module.exports = {diagnosticText, distinctTitles, projectLabels, readableName, technicalField, shownJson};
