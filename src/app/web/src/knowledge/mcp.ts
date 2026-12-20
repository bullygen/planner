import {diagnosticText} from '../../../ide_extension/presentation.cjs';

export const clients = {'codex-desktop':'Codex Desktop', 'claude-code':'Claude Code', 'open-webui':'Open WebUI', other:'Другой MCP-клиент'};
export type Client = keyof typeof clients;
export const firstPrompt = 'Вызови get_context в APS. Покажи доступные проекты и мои права. Если проект уже выбран, назови его ветвь и ревизию. Ничего не изменяй.';
export const scopeNames: Record<string, string> = { read: 'Читать', fork: 'Создавать ветви', 'fork.project': 'Копировать в отдельный проект',
  edit: 'Редактировать', run: 'Запускать задания', 'docs.edit': 'Редактировать статьи' };
export const rights = (scopes: string[]) => scopes.map(s => scopeNames[s]).filter(Boolean).join(', ').toLowerCase();

export function desktopSettings(token: string, url: string) {
  const header = 'Bearer ' + token;
  const config = '[mcp_servers.aps]\nurl = ' + JSON.stringify(url) +
    '\nhttp_headers = { Authorization = ' + JSON.stringify(header) + ' }\n';
  return { url, header, config };
}

export function claudeCommand(url:string, terminal:string) {
  const config = JSON.stringify({mcpServers:{aps:{type:'http',url,headers:{Authorization:'Bearer ${APS_MCP_TOKEN}'}}}});
  const quote = (value:string) => "'" + value.replaceAll("'", terminal === 'bash' ? "'\"'\"'" : "''") + "'";
  const missing = 'Установите Claude Code или добавьте claude в PATH.';
  const client = 'claude --mcp-config ' + quote(config);
  if (terminal === 'bash') return 'bash -c ' + quote('command -v claude >/dev/null || { echo "'+missing+'" >&2; exit 127; }; ' +
    'IFS= read -rs -p "Токен APS: " APS_MCP_TOKEN && echo && test -n "$APS_MCP_TOKEN" && export APS_MCP_TOKEN && exec "$@"') + ' aps ' + client;
  return '& { if (!(Get-Command claude -ErrorAction SilentlyContinue)) { throw "'+missing+'" }; '+
    '$previous=$env:APS_MCP_TOKEN; try { $secret=Read-Host "Токен APS" -AsSecureString; '+
    "$env:APS_MCP_TOKEN=[Net.NetworkCredential]::new('', $secret).Password; if ($env:APS_MCP_TOKEN) { " +
    client + ' } } finally { $env:APS_MCP_TOKEN=$previous; if ($secret) { $secret.Dispose() } } }';
}

export async function checkRoute(url:string) {
  const response=await fetch(url,{method:'POST',credentials:'omit',redirect:'error',signal:AbortSignal.timeout(6000)});
  if(response.status!==401 || !/^Bearer\b/i.test(response.headers.get('www-authenticate')??''))
    throw Error(diagnosticText('2111_UI_MCP_HTTP_FAILURE: Проверьте адрес MCP и доступность APS. HTTP '+response.status));
}
const fields={
  document:['document_id','path','commit'],ide:['workspace_id','path','commit'],
  graph:['node'],queue:['run_id'],table:['run_id'],gantt:['run_id','step','variant'],
  analysis:['run_id','workspace_id']
};
export type DisplayTarget={project_id:string;branch_id:string;revision:string;view:keyof typeof fields;
  document_id?:string;workspace_id?:string;path?:string;commit?:string;node?:string;run_id?:string;step?:string;variant?:string};

// An ordinary location has no display target. A malformed display link must not fall through to a different object.
export function displayTarget(hash:string):DisplayTarget|null|undefined {
  const params=new URLSearchParams(hash.slice(1));
  if(!params.has('view')&&!params.has('project_id'))return;
  const data=Object.fromEntries(params) as DisplayTarget;
  const {view,project_id,branch_id,revision,run_id,workspace_id,path,commit,document_id}=data;
  if(!Object.hasOwn(fields,view)||!project_id||!branch_id||!revision)return null;
  const keys=['project_id','branch_id','revision','view',...fields[view]];
  for(const [key,value] of params)if(!keys.includes(key)||!value||value.length>1024||params.getAll(key).length>1||/[\0\r\n]/.test(value))return null;
  for(const id of [project_id,branch_id,revision,run_id,workspace_id,commit])
    if(id&&!/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(id))return null;
  for(const name of [path,document_id])if(name&&(name.includes('\\')||name.split('/').some(s=>!s||s==='.'||s==='..')))return null;
  if(view==='document'&&(document_id?(path||commit):!(path&&commit)))return null;
  if((view==='ide'||view==='analysis')&&!workspace_id)return null;
  if(['table','gantt','analysis'].includes(view)&&!run_id)return null;
  return data;
}
