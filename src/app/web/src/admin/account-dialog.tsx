import X from 'lucide-react/icons/x';
import {MenuButton} from '../menu-button.tsx';
import Save from 'lucide-react/icons/save';
import Trash2 from 'lucide-react/icons/trash-2';
import UserPlus from 'lucide-react/icons/user-plus';
import {useEffect, useRef, useState} from 'react';
import {request} from '../api.ts';

export type Account = {user_id:string; username:string; role:string; active:boolean; deleted:boolean;
  created:number; sessions:number; open_projects:string[]};
export type Action = {mode:'create'|'self'} | {mode:'rename'|'reset'|'delete'; user:Account};
const headings = {create:'Добавить пользователя', rename:'Переименовать пользователя',
  reset:'Сбросить пароль', delete:'Удалить пользователя', self:'Сменить пароль'};
export const roles:Record<string,string> = {member:'Участник', viewer:'Наблюдатель', planner:'Планировщик', admin:'Администратор'};

export function AccountDialog({action,close,done}:{action:Action;close:()=>void;done:()=>void}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const {mode}=action;
  const target='user' in action ? action.user : undefined;
  const [busy,setBusy]=useState(false), [error,setError]=useState('');
  useEffect(()=>{dialog.current?.showModal();},[]);
  async function submit(data:FormData) {
    setBusy(true); setError('');
    const base='/api/admin/users';
    const username=String(data.get('username')??'').trim();
    const password=String(data.get('password')??'');
    try {
      if(mode==='self') await request('/api/session/password',{new_password:password});
      else if(mode==='create') await request(base,{username,password,role:data.get('role')});
      else if(target) {
        const path=base+'/'+encodeURIComponent(target.user_id);
        if(mode==='delete') await request(path,undefined,undefined,'DELETE');
        else await request(path,mode==='rename'?{username}:{new_password:password},undefined,'PATCH');
      }
      done();
    } catch(reason) { setError(reason instanceof Error ? reason.message : String(reason)); setBusy(false); }
  }
  return <dialog ref={dialog} aria-labelledby="account-task" className="account-dialog"
    onCancel={event=>{event.preventDefault(); if(!busy) close();}}>
    <h2 id="account-task">{headings[mode]}</h2>
    {target && <strong>{target.username}</strong>}
    <form onSubmit={event=>{event.preventDefault(); void submit(new FormData(event.currentTarget));}}>
      {(mode==='create'||mode==='rename') && <label>Имя пользователя
        <input required name="username" autoComplete="off" maxLength={64} defaultValue={target?.username}/></label>}
      {mode==='create' && <label>Роль<select name="role" defaultValue="member">{Object.entries(roles).map(
        ([value,label])=><option key={value} value={value}>{label}</option>)}</select></label>}
      {mode!=='rename'&&mode!=='delete'&& <><label>Новый пароль
        <input type="password" autoComplete="new-password" name="password" required minLength={12} maxLength={1024}/></label>
        <small>Не менее 12 символов.</small></>}
      {mode==='delete'&& <p>Пользователь потеряет доступ. Проекты и история изменений сохранятся.</p>}
      {mode!=='create'&& <p>{mode==='self'?'Войдите снова после смены пароля.':'Все сеансы пользователя завершатся.'}</p>}
      {error&& <p role="alert">{error}</p>}
      <footer><MenuButton icon={X} label="Отмена" type="button" disabled={busy} onClick={close}/>
        <MenuButton icon={mode==='create'?UserPlus:mode==='delete'?Trash2:Save} label={mode==='create'?'Создать':mode==='delete'?'Удалить':'Сохранить'} disabled={busy}/></footer>
    </form>
  </dialog>;
}
