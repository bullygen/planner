import {diagnosticText} from '../../../ide_extension/presentation.cjs';
export type Client = 'Codex' | 'Claude Code';
export const scopeNames: Record<string, string> = { read: 'Читать', fork: 'Создавать ветви', 'fork.project': 'Копировать в отдельный проект',
  edit: 'Редактировать', run: 'Запускать задания', 'docs.edit': 'Редактировать статьи' };
export const rights = (scopes: string[]) => scopes.map(s => scopeNames[s]).filter(Boolean).join(', ').toLowerCase();

function endpoint(path: string) {
  const target = new URL(path, window.location.origin);
  if (target.hostname === 'aps.localhost') target.hostname = '127.0.0.1';
  return target.href;
}

const desktopPath = '/mcp/desktop/';
export function desktopSettings(token: string) {
  const url = endpoint(desktopPath);
  const header = 'Bearer ' + token;
  const config = '[mcp_servers.aps]\nurl = ' + JSON.stringify(url) +
    '\nhttp_headers = { Authorization = ' + JSON.stringify(header) + ' }\n';
  return { url, header, config };
}

// Only a URL derived from the browser origin enters the shell command.
// Project metadata and the bearer token are never command arguments.
export function clientSettings(client: Client, terminal: string) {
  const url = endpoint('/mcp/');
  const codex = client === 'Codex';
  const claude = { mcpServers: { aps: { type: 'http', url, headers: { Authorization: 'Bearer ${APS_MCP_TOKEN}' } } } };
  const config = codex
    ? '[mcp_servers.aps]\nurl = ' + JSON.stringify(url) + '\nbearer_token_env_var = "APS_MCP_TOKEN"'
    : JSON.stringify(claude, null, 2);
  const arg = codex
    ? 'mcp_servers.aps={url=' + JSON.stringify(url) + ',bearer_token_env_var="APS_MCP_TOKEN"}'
    : JSON.stringify(claude);
  const quote = (value:string) => "'" + value.replaceAll("'", terminal === 'bash' ? "'\"'\"'" : "''") + "'";
  const cli = (codex ? 'codex -c ' : 'claude --mcp-config ') + quote(arg);
  const probe = (terminal === 'bash' ? 'curl' : 'curl.exe') + ' -isS --max-time 6 -X POST ' + quote(url);
  const locate = 'if ! command -v "$1" >/dev/null; then ' +
    (codex ? 'if test -x /usr/lib/chatgpt/resources/codex; then shift; set -- /usr/lib/chatgpt/resources/codex "$@"; else ' : '') +
    'echo "Установите $1 или добавьте команду в PATH." >&2; exit 127; ' + (codex ? 'fi; ' : '') + 'fi; ';
  const command = terminal === 'bash'
    ? 'bash -c ' + quote(locate + 'IFS= read -rs -p "Токен APS: " APS_MCP_TOKEN && echo && test -n "$APS_MCP_TOKEN" && export APS_MCP_TOKEN && exec "$@"') + ' aps ' + cli
    : '& { $previous=$env:APS_MCP_TOKEN; try { $secret=Read-Host "Токен APS" -AsSecureString; ' +
      "$env:APS_MCP_TOKEN=[Net.NetworkCredential]::new('', $secret).Password; if ($env:APS_MCP_TOKEN) { " +
      cli + ' } } finally { $env:APS_MCP_TOKEN=$previous } }';
  return { config, command, probe, url };
}

export async function copyText(value: string, message: string, report: (text: string) => void) {
  try {
    await navigator.clipboard.writeText(value);
    report(message);
    return;
  } catch { /* The clipboard API is unavailable over HTTP on a LAN. */ }
  const field = document.createElement('textarea');
  const previous = document.activeElement;
  field.className = 'agent-clipboard';
  field.readOnly = true;
  field.value = value;
  // The rest of the document cannot receive focus while a modal is open.
  (previous?.closest('dialog[open]') ?? document.body).append(field);
  try {
    field.select();
    if (document.execCommand('copy')) { report(message); return; }
  } catch { /* Manual copying is still available. */ }
  finally {
    field.remove();
    if (previous instanceof HTMLElement) previous.focus({preventScroll: true});
  }
  report(diagnosticText('1955_UI_CLIPBOARD_DENIED: Браузер запретил копирование. Откройте нужное поле, выделите текст и скопируйте вручную.'));
}

async function connect(token: string, path: string, tool: string) {
  let protocolVersion = '2025-11-25';
  let id = 0;
  async function rpc(method: string, params = {}, notification = false) {
    const response = await fetch(path, {method: 'POST', credentials: 'omit', redirect: 'error',
      headers: {Authorization:'Bearer ' + token, Accept:'application/json, text/event-stream',
        'Content-Type':'application/json', 'MCP-Protocol-Version':protocolVersion},
      body: JSON.stringify({jsonrpc:'2.0', id:notification ? undefined : ++id, method, params})});
    if (response.status === 401) throw Error(diagnosticText('2115_UI_MCP_TOKEN_INVALID: Токен недействителен. Создайте новый.'));
    if (response.status === 403) throw Error(diagnosticText('0942_PROJECT_FORBIDDEN: Проверьте доступ к проекту.'));
    if (!response.ok) throw Error(diagnosticText('2111_UI_MCP_HTTP_FAILURE: HTTP ') + response.status);
    if (notification) return;
    const reply = await response.json();
    if (reply.id !== id || !reply.result || reply.result.isError) throw Error(diagnosticText('2110_UI_MCP_CALL_FAILED: Не удалось выполнить ') + method);
    return reply.result;
  }
  const server = await rpc('initialize', {protocolVersion, capabilities:{}, clientInfo:{name:'aps-browser-check', version:'1'}});
  if (server.serverInfo?.name !== 'APS') throw Error(diagnosticText('2113_UI_MCP_PROTOCOL_MISMATCH: Сервер APS не подтвердил протокол.'));
  protocolVersion = server.protocolVersion;
  await rpc('notifications/initialized', {}, true);
  const {tools} = await rpc('tools/list');
  if (!tools?.some((item: {name: string}) => item.name === tool)) throw Error(diagnosticText('2114_UI_MCP_READER_UNAVAILABLE: Чтение проектов недоступно.'));
  return rpc;
}

export async function verifyDesktop(token: string) {
  const rpc = await connect(token, desktopPath, 'list_projects');
  const result = await rpc('tools/call', {name:'list_projects', arguments:{}});
  if (!Array.isArray(result.structuredContent?.projects)) throw Error(diagnosticText('2112_UI_MCP_PROJECTS_UNAVAILABLE: Список проектов недоступен.'));
}

export async function verifyAccess(token: string, project: string, branch: string) {
  const rpc = await connect(token, '/mcp/', 'inspect_project');
  const result = await rpc('tools/call', {name:'inspect_project', arguments:{branch_id:branch, limit:1}});
  const content = result.structuredContent;
  if (content?.project_id !== project || content.branch_id !== branch) throw Error(diagnosticText('2109_UI_MCP_BRANCH_MISMATCH: Проверьте выбранную ветвь проекта.'));
  return content.access.capabilities as string[];
}
