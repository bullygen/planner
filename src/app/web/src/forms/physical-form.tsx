import { useState } from 'react';
import { getDefaultRegistry } from '@rjsf/core';
import type { ObjectFieldTemplateProps } from '@rjsf/utils';

const NativeObject = getDefaultRegistry().templates.ObjectFieldTemplate;
const groups: Record<string, string[]> = {
  'Телескоп и приём сигнала': ['system_instruments','stations','science','sources','eop','minimum_stations_per_science_scan','scan_duration_range_s'],
  'Геометрия и динамика': ['soap_payload','orientation','wheel_momentum_limits_nms','ground_drive'],
  'Питание, тепло и передача': ['resources','system_transmitters'],
  'Расчёт': ['geometry_step_s','soap_timeout_s','planning_metrics','objectives'],
};

export function PhysicalObject(props: ObjectFieldTemplateProps) {
  const path = props.fieldPathId.path.join('.');
  const [selected, setSelected] = useState('');
  if (path === 'snapshot.config') {
    const sections = Object.entries(groups).map(([title,names])=>({
      title, properties:props.properties.filter(p=>names.includes(p.name))})).filter(g=>g.properties.length);
    const rest = props.properties.filter(p=>!Object.values(groups).some(keys=>keys.includes(p.name)));
    if (rest.length) sections.push({title:'Другие параметры', properties:rest});
    const active = sections.find(g=>g.title===selected) ?? sections[0];
    if (!active) return <NativeObject {...props}/>;
    return <fieldset><legend>{props.title}</legend><label>Какие параметры настроить<select value={active.title} onChange={e=>setSelected(e.target.value)}>
      {sections.map(g=><option key={g.title}>{g.title}</option>)}</select></label>
      {sections.map(g=><div key={g.title} hidden={g!==active} onInvalidCapture={()=>setSelected(g.title)}>{g.properties.map(p=>p.content)}</div>)}</fieldset>;
  }
  const secondary = path === 'snapshot' ? ['sandbox','profile','time_quantum_s'] : path === '' ? ['seed','goals'] : [];
  if (!secondary.length) return <NativeObject {...props}/>;
  return <><NativeObject {...props} properties={props.properties.filter(p=>!secondary.includes(p.name))}/>
    <details><summary>{path ? 'Параметры вычисления' : 'Задания и зерно генератора'}</summary>
      {props.properties.filter(p=>secondary.includes(p.name)).map(p=>p.content)}</details></>;
}
