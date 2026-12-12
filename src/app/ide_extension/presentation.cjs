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

module.exports = {distinctTitles, readableName, technicalField, shownJson};
