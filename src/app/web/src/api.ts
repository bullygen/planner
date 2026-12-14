import {readableName} from './presentation.ts';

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
    super(readableName(body.message ?? body.error ?? body.code, `HTTP ${status}`));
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
