import { useState } from 'react';
import { distinctTitles, readableName } from '../presentation.ts';
import { activityStyle } from './calendar-lanes.ts';
import { slotKey, type Member, type Patch, type Slot } from './calendar-draft.ts';

type Props = {
  slots: Slot[]; labels: Record<string,string>; quantum: number; horizon: number;
  start: string | null; setStart: (value:string) => void; add: (value:Patch) => void;
};

function slotTitle(slot:Slot | Member) {
  if ('block_name' in slot) return 'Блок, ' + readableName(slot.block_name,'Сеанс');
  const kind = slot.kind === 'science_scan' ? 'Наблюдение' : activityStyle(slot.kind).label;
  return [kind, readableName(slot.target_id,''), 'goal_id' in slot && readableName(slot.goal_id,'Заявка')].filter(Boolean).join(', ');
}

export function BlockMembers({members,start,labels}:{members:Member[]; start:number; labels:Props['labels']}) {
  return <section aria-label="Состав блока">
    <p>Длительность блока фиксирована. Измените начало, чтобы перенести все действия вместе.</p>
    <ol>{members.map((member,i) => {
      const time = start + member.start_s;
      return <li key={i}>{Number.isFinite(time) && <strong>{time}–{time+member.duration_s} с, </strong>}
        {slotTitle(member)}{member.resources.map(id=>', '+readableName(labels[id] ?? id,'Участник'))}</li>;
    })}</ol>
  </section>;
}

export default function SlotForm({slots,labels,quantum,horizon,start,setStart,add}:Props) {
  const [goal, setGoal] = useState('');
  const [duration, setDuration] = useState<string|null>(null);
  const slot = slots.find(s => slotKey(s) === goal) ?? slots[0];
  if (!slot) return <p>Нет доступных заявок и блоков. Выберите другое расписание или измените время существующего действия.</p>;
  const times = slot.windows.length ? slot.windows : [[0,horizon]];
  const begin = start ?? String(times[0][0]);
  const block = 'block_name' in slot;
  const length = block ? String(slot.duration_s) : duration ?? String(slot.duration_s);
  const targets = distinctTitles(slots.map(s => ({id:slotKey(s),title:slotTitle(s)})), 'Заявка');
  return <form onSubmit={event => {
    event.preventDefault();
    const insert = block ? {block_name:slot.block_name,block_hash:slot.block_hash} : {goal_id:slot.goal_id};
    add({ insert, start_s:Number(begin), duration_s:Number(length) });
  }}>
    <div className="calendar-controls">
      <label>Заявка или блок<select value={slotKey(slot)} onChange={event => {
        setGoal(event.target.value); setDuration(null);
      }}>{targets.map(({id,title}) => <option key={id} value={id}>{title}</option>)}</select></label>
      <label>Начало действия, с<input type="number" required min={0} max={horizon} step={quantum}
        value={begin} onChange={event=>setStart(event.target.value)}/></label>
      <label>Длительность действия, с<input type="number" required disabled={block} min={0} max={horizon} step="any"
        value={length} onChange={event=>setDuration(event.target.value)}/></label>
      <button disabled={Number(length)<=0}>Вставить в черновик</button>
    </div>
    <p>{block ? 'Блок проекта' : slot.repeat ? 'Повторное наблюдение' : 'Свободная цель'}.
      {' Участники — '+(slot.resources.map(id=>readableName(labels[id] ?? id,'Участник')).join(', ') || 'не указаны')}.
      {' Допустимое время — '+times.map(([a,b])=>a+'–'+b+' с').join(', ')}.</p>
    {block && <BlockMembers members={slot.members} start={begin ? Number(begin) : NaN} labels={labels}/>}
  </form>;
}
