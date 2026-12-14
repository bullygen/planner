import type {ButtonHTMLAttributes} from 'react';
import {FileCode2, FileJson2, FileText, type LucideIcon} from './icons.ts';

export function Tool({icon:Icon,label,shortcut,...props}:ButtonHTMLAttributes<HTMLButtonElement>&{
  icon:LucideIcon;label:string;shortcut?:string;
}){
  const hint=shortcut?label+' ('+shortcut+')':label;
  return <button type="button" className="ide-icon" aria-label={label} title={hint} {...props}>
    <Icon size={17} aria-hidden="true"/>
  </button>;
}

export function FileIcon({path}:{path:string}){
  const Icon=path.endsWith('.py')?FileCode2:path.endsWith('.json')?FileJson2:FileText;
  return <Icon size={16} color={path.endsWith('.py')?'#3071b6':'#9a6814'} aria-hidden="true"/>;
}
