import {useRef,useState} from 'react';
import Monitor from 'lucide-react/icons/monitor';
import X from 'lucide-react/icons/x';
import {MenuButton} from '../menu-button.tsx';
import AgentAccess from './agent-access.tsx';

export function DesktopButton({user}:{user:string}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [opened,open]=useState(false);
  return <>
    <MenuButton icon={Monitor} label="Codex Desktop" onClick={()=>{open(true);dialog.current?.showModal();}}/>
    <dialog className="agent-access desktop-dialog" ref={dialog} onClose={()=>open(false)} aria-labelledby="desktop-title">
      <div className="desktop-title"><h2 id="desktop-title">Codex Desktop</h2>
        <MenuButton compact icon={X} label="Закрыть" onClick={()=>dialog.current?.close()}/></div>
      {opened&&<AgentAccess user={user}/>}
    </dialog>
  </>;
}
