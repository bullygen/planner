'use strict';

const { randomUUID } = require('node:crypto');

function connection(value) {
  const url = new URL(value.origin);
  if (url.username || url.password || url.search || url.hash || url.pathname !== '/' ||
      !(url.protocol === 'https:' || url.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]', 'aps.localhost'].includes(url.hostname))) {
    throw new Error('2034_UI_IDE_ORIGIN_INSECURE: Нужен HTTPS origin APS; HTTP разрешён только для локального APS.');
  }
  if (!/^aps_[a-f0-9]{32}$/.test(value.project) || !/^[a-f0-9]{32}$/.test(value.workspace) ||
      typeof value.token !== 'string' || !value.token.startsWith('aps_')) throw new Error('2000_UI_IDE_CONNECTION_FIELDS: Нужны project_id, workspace_id и scoped token.');
  return { origin: url.origin, project: value.project, workspace: value.workspace, token: value.token };
}

function connectionFromText(text) {
  try {
    return connection(JSON.parse(text));
  } catch (error) {
    if (/^\d{4}_UI_/.test(error.message)) throw error;
    throw new Error('1999_UI_IDE_CONNECTION_DOCUMENT: Вставьте подключение, скопированное в рабочей области APS.');
  }
}

class WorkspaceClient {
  constructor(value, transport = fetch) {
    this.value = connection(value); this.transport = transport;
    this.project = this.value.origin + '/api/v1/projects/' + this.value.project;
    this.base = this.project + '/workspaces/' + this.value.workspace;
  }

  request(path = '', body, key) {
    return this.send(this.base + path, body === undefined ? {} : { method: 'POST', body: JSON.stringify(body),
      headers: { 'Content-Type': 'application/json', ...(key ? { 'Idempotency-Key': key } : {}) } });
  }

  async send(url, { method = 'GET', headers, body, download, filename } = {}) {
    const response = await this.transport(url, { method, redirect: 'error', body,
      headers: { Accept: download ? 'application/octet-stream' : 'application/json',
        Authorization: 'Bearer ' + this.value.token, ...headers },
      ...(method === 'PUT' ? { duplex: 'half' } : {}),
      signal: AbortSignal.timeout(download || method === 'PUT' ? 600000 : 20000) });
    if (response.status === 204) return null;
    if (download && response.ok) return response.body;
    const result = await response.json();
    if (!response.ok) {
      const error = new Error(result.message || result.code || '2018_UI_IDE_HTTP_NO_DETAILS: Сервер APS отклонил запрос без пояснения (HTTP ' + response.status + ').');
      error.status = response.status; error.receipt = result; throw error;
    }
    if (filename && decodeURIComponent(response.headers.get('X-APS-Input-Name')) !== filename)
      throw Error('2021_UI_IDE_INPUT_ALREADY_NAMED: Эти данные уже сохранены в проекте под другим именем. Выберите его во входных файлах.');
    return result;
  }

  inputs(after = '') { return this.send(this.project + '/inputs?' + new URLSearchParams({ after })); }
  download(sha) { return this.send(this.project + '/inputs/' + sha, { download: true }); }
  upload(filename, sha, size, body, previous) {
    const params = new URLSearchParams({ filename, size_bytes: size, ...(previous ? { replace_sha256: previous } : {}) });
    return this.send(this.project + '/inputs/' + sha + '?' + params, { method: 'PUT', body, filename,
      headers: { 'Content-Type': 'application/octet-stream', 'Content-Length': String(size) } });
  }

  read() { return this.request(); }
  readPreview(base, after, clientId) {
    return this.request('/live-preview?' + new URLSearchParams({ ...base, side: 'editor', after: String(after),
      ...(clientId ? { client_id: clientId } : {}) }));
  }
  sendPreview(base, change) { return this.request('/live-preview', { ...base, ...change, side: 'editor' }); }
  shareSelection(body, key) { return this.request('/selection', body, key); }
  generator(objectName, revision) {
    return this.request('/generator?' + new URLSearchParams({ object_name: objectName, base_revision: revision }));
  }
  file(path, revision) { return this.request('/file?' + new URLSearchParams({ path, ...(revision ? { revision } : {}) })); }
  history(revision) { return this.request('/history' + (revision ? '?' + new URLSearchParams({ revision }) : '')); }
  revision(commit) { return this.request('/history/' + encodeURIComponent(commit)); }
  save(version, path, text, key = randomUUID()) { return this.request('/files', { version, changes: { [path]: text } }, key); }
  saveFiles(version, changes, key = randomUUID(), message) { return this.request('/files', { version, changes, message }, key); }
  mergePreview(state, targetGraph, revision, key = randomUUID()) {
    return this.request('/merges', { version: state.version, target_graph: targetGraph, target_revision: revision }, key);
  }
  mergeFile(id, path) { return this.request('/merges/' + encodeURIComponent(id) + '/file?' + new URLSearchParams({ path })); }
  mergeApply(id, version, resolutions, key = randomUUID()) {
    return this.request('/merges/' + encodeURIComponent(id) + '/apply', { version, resolutions }, key);
  }
  preparationPreview(state, job, output, key = randomUUID()) {
    return this.request('/preparations', { version: state.version, base_revision: state.current_project_revision,
      job_id: job, output_name: output }, key);
  }
  preparation(id) { return this.request('/preparations/' + encodeURIComponent(id)); }
  adoptPreparation(id, version, key = randomUUID()) {
    return this.request('/preparations/' + encodeURIComponent(id) + '/apply', { version }, key);
  }
  validate(state, bindings) { return this.request('/validate', { version: state.version, base_revision: state.base_revision, bindings }); }
  apply(state, graphName, bindings, key = randomUUID()) {
    return this.request('/apply', { version: state.version, base_revision: state.base_revision, graph_name: graphName, bindings }, key);
  }
  run(state, bindings, budget, environment, key = randomUUID()) {
    return this.request('/jobs', { version: state.version, bindings, budget, environment }, key);
  }
  job(id, result = false) { return this.request('/jobs/' + encodeURIComponent(id) + (result ? '?result=true' : '')); }
  jobs() { return this.request('/jobs'); }
  scriptInputs(offset, job) {
    const query = new URLSearchParams({ ...(job ? { job_id: job } : {}), offset, limit: 20 });
    return this.request('/script-inputs?' + query);
  }
  applyScript(state, name, configuration, key = randomUUID()) {
    return this.request('/scripts', { version: state.version, base_revision: state.base_revision, name, configuration }, key);
  }
  runScript(version, scriptRequest, budget, environment, key = randomUUID()) {
    return this.request('/scripts/jobs', { version, script_request: scriptRequest, budget, environment }, key);
  }
}

module.exports = { WorkspaceClient, connection, connectionFromText };
