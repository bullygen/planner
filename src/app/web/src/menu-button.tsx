import type {ButtonHTMLAttributes} from 'react';
import type {LucideIcon} from 'lucide-react';

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {icon:LucideIcon; label:string; compact?:boolean};

export function MenuButton({icon:Icon,label,compact,className='',title=label,...props}:Props){
  return <button className={'menu-command '+(compact?'menu-compact ':'')+className}
    title={title} aria-label={label} {...props}>
    <Icon aria-hidden="true" size={compact?17:16}/>{!compact && label}
  </button>;
}
