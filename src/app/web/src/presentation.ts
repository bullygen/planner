/** Keep machine identities in option values, requests and downloads. */
export function readableName(value: unknown, fallback = 'Сохранено') {
  const original = String(value ?? '').trim();
  const clean = original.replace(/\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b/gi, '')
    .replace(/\s+\u00b7\s+/g, ', ')
    .replace(/(?<![a-z0-9.])(?:sha256:|aps_|u:)?[0-9a-f]{32,64}(?![a-z0-9.])/gi, '')
    .replace(/(?:[_-][0-9a-f]{8,31})+(?=$|[\s.,)/])/gi,'')
    .replace(/(?<![a-z0-9.])[0-9a-f]{16,31}(?![a-z0-9.])/gi,'')
    .replace(/[\s:\u00b7_-]+$/, '').trim();
  return clean || fallback;
}
export function when(value: string | number | undefined) {
  if (!value) return '';
  const date = new Date(typeof value === 'number' ? value * 1000 : value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('ru-RU');
}
export function technicalField(key: string) {
  return /(?:sha(?:1|256|512)|digest|fingerprint|(?:^|_)hash(?:$|_)|(?:^|_)(?:commit|revision|version)(?:s?$|_id$)|passport(?:$|_)|^published_versions$|^job_id$|^workspace_id$|^request_key$)/i.test(key);
}
export function shownJson(value: unknown) {
  return JSON.stringify(value, (_key, item) => {
    if (typeof item === 'string') return readableName(item, item === '' ? '' : 'Сохранено');
    if (!item || typeof item !== 'object' || Array.isArray(item)) return item;
    const clean: Record<string,unknown>=Object.create(null);
    for (const [key,val] of Object.entries(item)) {
      if (technicalField(key)) continue;
      const label=readableName(key,'Запись');
      let name=label, ordinal=1;
      while(Object.hasOwn(clean,name)) name=label+' '+ ++ordinal;
      clean[name]=val;
    }
    return clean;
  },2);
}
