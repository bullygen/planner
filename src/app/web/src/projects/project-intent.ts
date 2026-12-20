import {diagnosticText} from '../../../ide_extension/presentation.cjs';
import { requestId } from '../request-id.ts';
// Retain the key and title of a submitted fork or proposal while its acknowledgement is uncertain.
export function pendingTitle(storage: Storage, slot: string): { title: string; key: string } | null {
  const raw = storage.getItem(slot);
  if (!raw) return null;
  const saved = JSON.parse(raw);
  if (typeof saved?.title !== 'string' || typeof saved.key !== 'string' || !/^[a-f0-9-]{36}$/.test(saved.key))
    throw new Error(diagnosticText('2182_UI_TAB_REQUEST_CORRUPT: Повреждён сохранённый запрос вкладки'));
  return saved;
}

export function keyForTitle(storage: Storage, slot: string, title: string) {
  const saved = pendingTitle(storage, slot);
  if (saved?.title === title) return saved.key;
  const key = requestId();
  storage.setItem(slot, JSON.stringify({ key, title }));
  return key;
}

export function restoredTitle(slot: string) {
  try { return pendingTitle(sessionStorage, slot)?.title ?? ''; }
  catch { return ''; }
}
