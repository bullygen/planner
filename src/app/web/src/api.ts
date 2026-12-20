import {useInfiniteQuery} from '@tanstack/react-query';
import {diagnosticText,readableName} from './presentation.ts';

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type ArticleTarget = { path: string; commit: string };
export type Entity = { type: string; name: string; [key: string]: unknown };
export type Access = { capabilities: string[]; read_paths: string[]; write_paths: string[] };
export type Branch = { project_id: string; branch_id: string; revision: string; head_revision: string;
  active_workflow: string | null; soap_tables?: {name:string; size_bytes:number}[]; protected: boolean; is_branch_owner?: boolean;
  project: { items?: Record<string, Entity> }; access: Access };
export type Job = { id?: string; branch_id?: string; status: string; phase: string; version: number; requested?: string; error?: unknown;
  revision?: string; compute_budget?: Record<string, number>; resource_wait?: unknown; resource_allocation?: unknown };
export type Catalogue = { public_operations: Record<string, unknown>; fields: Record<string, Record<string, unknown>>;
  descriptions: Record<string, string>; field_descriptions: Record<string, Record<string, string>> };

export class ApiError extends Error {
  constructor(public status: number, public body: Record<string, unknown>) {
    super(diagnosticText(readableName(body.message ?? body.error ?? body.code, `HTTP ${status}`), body.code ?? body.error_code));
  }
}

let csrf: string | undefined;
export function setCsrf(value: string | undefined) { csrf = value; }

export async function request<T>(path: string, body?: unknown, idempotencyKey?: string,
    method: 'POST' | 'PUT' | 'GET' | 'DELETE' | 'PATCH' = body === undefined ? 'GET' : 'POST', expectedEtag?: string): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (expectedEtag === 'absent') headers['If-None-Match'] = '*';
  else if (expectedEtag) headers['If-Match'] = '"' + expectedEtag + '"';
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
  }
  if (method !== 'GET' && csrf) headers['X-CSRF-Token'] = csrf;
  const response = await fetch(path, { method,
    credentials: 'same-origin', headers, body: body === undefined ? undefined : JSON.stringify(body) });
  const value = await response.json();
  if (!response.ok) throw new ApiError(response.status, value);
  return value as T;
}

export const projectUrl = (id: string) => '/api/v1/projects/' + encodeURIComponent(id);
export const branchUrl = (id: string, branch: string) => projectUrl(id) + '/branches/' + encodeURIComponent(branch);

export type UploadedInput={filename:string;reference:{sha256:string;size_bytes:number;media_type:string}};
export async function uploadInput(project:string,file:Blob,filename:string,replace?:string):Promise<UploadedInput> {
  const params=new URLSearchParams({filename,size_bytes:String(file.size)});
  if(replace)params.set('replace_sha256',replace);
  const mime=file.type.split(';')[0].trim();
  const response=await fetch(projectUrl(project)+'/inputs?'+params, {
    method:'POST', credentials:'same-origin', body:file,
    headers:{'X-CSRF-Token':csrf??'', 'Content-Type':mime||'application/octet-stream'}
  });
  const reference=await response.json();
  if(!response.ok)throw new ApiError(response.status,reference);
  const actual=response.headers.get('X-APS-Input-Name');
  return {filename:actual?decodeURIComponent(actual):filename,reference};
}

export function useBranchRuns(branch:Branch, allBranches=false) {
  const project=branch.project_id;
  return useInfiniteQuery({ queryKey: ['calendar-runs', project, branch.branch_id, allBranches], initialPageParam:0,
    queryFn: ({pageParam}) => request<{runs:{id:string;operation:string;object_name:string;status:string;created_at?:string;branch_id:string}[]}>(branchUrl(project, branch.branch_id) + '/runs?by_completion=true&limit=20&offset=' + pageParam + '&all_branches=' + allBranches),
    getNextPageParam:(page,_,offset) => page.runs.length===20 ? offset+20 : undefined, refetchInterval:4000 });
}
