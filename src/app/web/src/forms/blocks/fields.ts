import {physicalTitles} from './physical-titles.ts';
import type {World} from '../../world/world.ts';
import type {Step} from '../../workflow/graph.ts';
import type {RJSFSchema} from '@rjsf/utils';
import {readableName,technicalField} from '../../presentation.ts';

export const workflowNames: Record<string,string> = {
  prepare:'Подготовка сеанса', generate_training_instances:'Генерация сеансов', solve_teacher:'Планы учителя',
  perturb_plans:'Варианты планов', select_simulation_batch:'Отбор вариантов', simulate_training:'Моделирование',
  run_science_generator:'Разметка', build_dataset:'Сборка выборки', train:'Обучение', benchmark:'Сравнение с GDS',
  compare_decision_policies:'Сравнение методов', propose:'Предложение расписания', repair:'Подбор времени',
  schedule:'Планирование', check:'Проверка', simulate:'Исполнение', synthesize:'Измерения', infer:'Оценка',
  optimize_experiment_system:'Поиск L1',
  inspect:'Чтение данных', synthesize_instrument:'Измерение прибора',
  bind_experiment_system:'Привязка приборов и целей', compile_experiment_system:'Сборка программы целей',
  GenerationConfig:'Семейства сеансов',
};

const titles:Record<string,string>={
  ...physicalTitles,
  physical_checks:'Проверять физическую выполнимость',restarts:'Число запусков учителя',per_plan:'Вариантов на план',
  move_slots:'Сдвиг, слотов',max_rollouts:'Предел физических прогонов',per_instance:'Прогонов на задачу',
  sampling_mix:'Квоты по генераторам',diagnostic_every:'Период диагностики, прогонов',workers:'Число исполнителей',
  enabled:'Включено',max_pairs_per_instance:'Пар планов на задачу',configuration:'Конфигурация',dataset:'Выборка',
  module:'Модуль обучения',training_data:'Обучающие данные',initial_model:'Начальная модель',resume:'Продолжить обучение',
  training_run:'Результат обучения',model_entry:'Обученная модель',sandbox:'Пробный запуск',request:'Запрос модели',
  adapted:'Адаптированная сеть',scratch:'Сеть без предварительного обучения',input_ref:'Физическая модель',
  instrument_id:'Прибор',parameters:'Параметры',inputs:'Дополнительные входы',seed:'Зерно генератора',mode:'Режим',
  revalidate_block_configuration:'Повторно проверить конфигурацию блоков',goal_ids:'Цели',quantum_s:'Шаг времени, с',
  feedback:'Обратная связь',window_s:'Окно, с',repair_limit:'Предел исправлений',engine:'Алгоритм',variables:'Переменные',
  get:'Поле результата',get_active_items:'Активные элементы',get_all:'Все данные',get_by_value:'Поиск по значению',
  get_end_s:'Время окончания, с',get_inactive_items:'Неактивные элементы',get_item:'Элемент',get_items:'Список элементов',
  get_name:'Получить имя',get_project:'Проект',has_attribute:'Проверить атрибут',has_item:'Проверить элемент',name:'Имя',
  role:'Роль',confidence:'Доверительная вероятность',minimum_test_families:'Минимум проверочных семейств',
  max_instances:'Предел задач',split_limits:'Пределы выборок',minimum_structural_feasible_fraction:'Минимальная доля допустимых планов',
  maximum_failure_increase:'Допустимый рост доли отказов',minimum_cost_reduction:'Минимальное снижение стоимости',
  minimum_ranking_gain:'Минимальный прирост качества ранжирования',objective_absolute_tolerance:'Абсолютные допуски по критериям',
  max_ranking_pairs:'Предел сравниваемых пар',ranking_preference:'Веса критериев',inference:'Применение модели',
  beam_width:'Ширина луча поиска',top_k:'Число лучших вариантов',max_steps:'Предел шагов',max_expansions:'Предел раскрытий',
  max_repairs:'Предел исправлений',ood_range_tolerance:'Допуск за границами обучающей выборки',
  test:'Проверочная выборка',ood_test:'Проверка вне обучающего распределения',ut1_uncertainty:'Неопределённость UT1',
  soap_payload:'Модель SOAP',soap_timeout_s:'Предел времени SOAP, с',stations:'Наземные станции',science:'Научная обработка',
  system_instruments:'Приборы',system_transmitters:'Передатчики',sources:'Источники',receiver_bands:'Полосы приёмника',
  description:'Описание',gds:'Поиск GDS',eop:'Ориентация Земли',orientation:'Ориентация аппарата',resources:'Ресурсы',
  objectives:'Критерии',constraints:'Ограничения',planning_metrics:'Показатели плана',transition:'Переходы',
  system_support_goal_ids:'Служебные цели',wheel_momentum_limits_nms:'Пределы момента маховиков, Н·м·с',
  data_latency:'Задержка данных',geometry_step_s:'Шаг геометрии, с',target_observations_per_day:'Наблюдений в сутки',
  minimum_stations_per_science_scan:'Минимум станций на скан',observation_unit:'Единица наблюдения',
  sample_axis_rates:'Записывать скорости осей',scan_duration_range_s:'Диапазон длительности скана, с',
  station_id:'Обозначение станции',ecef_m:'Координаты ECEF, м',az_acceleration_deg_s2:'Ускорение по азимуту, °/с²',
  el_acceleration_deg_s2:'Ускорение по высоте, °/с²',az_limits_deg:'Пределы азимута, °',el_limits_deg:'Пределы высоты, °',
  max_az_speed_deg_s:'Скорость по азимуту, °/с',max_el_speed_deg_s:'Скорость по высоте, °/с',
  min_elevation_deg:'Минимальная высота, °',settle_s:'Успокоение, с',az_deg:'Азимут, °',el_deg:'Высота, °',
  available:'Доступна',initial_state:'Начальное положение',clock_noise:'Шумы часов',wet_turbulence:'Влажная турбулентность',
  attitude_modes:'Режимы ориентации',control_systems:'Системы управления',filenames:'Файлы',forces:'Силы',
  geometry:'Геометрия',simulation:'Моделирование',spacecraft:'Аппарат',polygons:'Грани',solar_panels:'Солнечные панели',
  area:'Площадь, м²',position:'Положение, м',normal:'Нормаль',reflectivity:'Доля отражения',specularity:'Зеркальная доля',
  mount:'Монтировка',axis_drive:'Привод осей',ground_drive:'Наземный привод',profile:'Профиль',goals:'Цели',
  config:'Настройки',generation:'Генерация задач',families:'Семейства сеансов',family_id:'Семейство',instances:'Задачи',
  split:'Часть выборки',intent:'Условия сеанса',data:'Данные',snapshot:'Физическая модель',domain:'Вид модели',time_quantum_s:'Шаг времени, с',
  horizon_s:'Горизонт, с',epoch_utc:'Эпоха, UTC',initial_schedule:'Начальное расписание',sunshade:'Экран',
  ra_rad:'Прямое восхождение, рад',dec_rad:'Склонение, рад',source_id:'Источник',frame:'Система координат'
};
export const blockTitle=(key:string)=>Object.hasOwn(titles,key)?titles[key]:readableName(key.replaceAll('_',' '),'Параметр');

// Defaults of the built-in operations. Provider schemas take precedence.
// Values are only shown as hints until explicitly selected by the operator.
const defaults:Record<string,Record<string,unknown>>={
  check:{revalidate_block_configuration:false},solve_teacher:{physical_checks:false},
  simulate_training:{workers:1,diagnostic_every:0},run_science_generator:{workers:1,enabled:true},
  build_dataset:{max_pairs_per_instance:64},train:{resume:false},
};
export type Contract={parameters_schema:RJSFSchema;parameter_variants?:Record<string,RJSFSchema>;provider_id?:string};
export function stepFields(step:Step,contract:Contract,types:string[]){
  const variant=types.length===1 ? contract.parameter_variants?.[types[0]] : undefined;
  const schema=variant ?? contract.parameters_schema;
  const supplied={...step.attributes,...step};
  const keys=new Set([...Object.keys(schema.properties??{}),...Object.keys(supplied)]);
  return [...keys].filter(key=>!['operation','attributes','task','after','obj'].includes(key) && !technicalField(key)).map(key=>{
    const item=schema.properties?.[key], rule=(item && typeof item==='object'?item:{}) as RJSFSchema;
    const fallback=Object.hasOwn(rule,'default')?rule.default:
      (!contract.provider_id || contract.provider_id==='asc-mission-planner')?defaults[step.operation]?.[key]:undefined;
    return {key,rule,required:!!schema.required?.includes(key),value:supplied[key],fallback,
      title:rule.title ?? (key==='configuration' && step.operation==='train'?'Настройки обучения':blockTitle(key))};
  });
}

export type Section={title:string;path:(string|number)[]};
export function modelSections(model:Record<string,any>,objectId=''):Section[]{
  const config=model.snapshot?.config, base=['snapshot','config'];
  const sections:Section[]=[];
  const id=objectId.slice(objectId.indexOf(':')+1);
  function add(title:string,...path:(string|number)[]){sections.push({title,path});}
  if(config){
    if(objectId.startsWith('station:') || objectId.startsWith('source:')){
      const station=objectId.startsWith('station:'), key=station?'stations':'sources';
      const index=Array.isArray(config[key])?config[key].findIndex((row:any)=>row?.[station?'station_id':'source_id']===id):-1;
      if(index>=0)add((station?'Монтировка и координаты ':'Источник ')+id,...base,key,index);
    }
    for(const [role,key] of [['instrument','system_instruments'],['transmitter','system_transmitters']]){
      if(objectId.startsWith(role+':') && config[key] && Object.hasOwn(config[key],id))add(blockTitle(key)+' · '+id,...base,key,id);
    }
    const keys=Object.keys(config);
    if(keys.includes('soap_payload'))keys.unshift(...keys.splice(keys.indexOf('soap_payload'),1));
    for(const key of keys)if(!technicalField(key))add(blockTitle(key),...base,key);
    for(const key of Object.keys(model.snapshot))if(!['config','name','type','provenance','goal_reference_fields'].includes(key)&&!technicalField(key))
      add(blockTitle(key),'snapshot',key);
  }
  for(const key of Object.keys(model))if(!['type','name','provenance','snapshot','data_schema','artifacts'].includes(key)&&!technicalField(key))
    add(key==='seed'?'Зерно опыта':blockTitle(key),key);
  if(model.provenance?.screen)add('Экран','provenance','screen');
  return sections;
}

// Service identities remain in the stored object. Ordinary values, including empty inputs, are visible.
const hiddenFields=new Set(['provenance','artifacts','schema','parameter_registry_binding']);
export function valueFields(value:Record<string,unknown>){
  return Object.entries(value).filter(([key])=>!technicalField(key)&&!hiddenFields.has(key));
}

export function recordFiles(value:unknown){
  const files=new Map<string,{key:string;bytes:number}>();
  function visit(item:any,key:string){
    if(!item||typeof item!=='object')return;
    if(item.type==='ArtifactRef'){
      files.set(item.sha256??key,{key,bytes:item.size_bytes});
      return;
    }
    for(const [name,child] of Object.entries(item))visit(child,name);
  }
  visit(value,'');
  return [...files.values()];
}

// Use existing board identities. Targets grouped into the catalogue are reached through its own node.
export function recordNodes(world:World,kind:string,row:Record<string,any>){
  const nodes=new Set<string>();
  const components=world.data.components;
  function component(id?:string){
    if(!id)return;
    nodes.add('component:'+id);
    if(components.some(c=>c.id===id&&c.roles.includes('target')))nodes.add('goal-collection');
  }
  function observation(item:Record<string,any>){
    nodes.add('goal-collection');
    component(item.target_id);
    item.instrument_ids?.forEach(component);
  }
  function transfer(item:Record<string,any>){
    const radio=world.data.connections.find(c=>c.id===item.connection_id);
    component(radio?.transmitter_id);
    component(radio?.receiver_id);
    item.instrument_ids?.forEach(component);
    for(const task of world.data.observations??[])if(item.observation_ids?.includes(task.id))observation(task);
  }
  switch(kind){
    case 'components':component(row.id);break;
    case 'model_bindings':component(row.component_id);if(row.input_ref)nodes.add('model:'+row.input_ref);break;
    case 'mounts':component(row.instrument_id);component(row.carrier_id);break;
    case 'connections':component(row.transmitter_id);component(row.receiver_id);break;
    case 'observations':observation(row);break;
    case 'transfers':transfer(row);break;
    case 'constraints':{
      const names=[row.expression?.before,row.expression?.after];
      for(const task of world.data.observations??[])if(names.includes(task.id))observation(task);
      for(const task of world.data.transfers??[])if(names.includes(task.id))transfer(task);
      if(!nodes.size)nodes.add('world');
      break;
    }
    case 'input':
      nodes.add('model:'+row.name);
      for(const binding of world.data.model_bindings??[])if(binding.input_ref===row.name)component(binding.component_id);
      break;
    default:nodes.add('world');
  }
  return [...nodes];
}

export function sessionRows(item:any):string[]{
  const rows=item?.type==='GenerationConfig' ? item.config?.generation?.families :
    item?.format_id==='vlbi-heldout-sessions-1.0' ? item.data?.cases : null;
  if(!Array.isArray(rows))return [];
  const split:Record<string,string>={train:'обучение',validation:'валидация',test:'проверка',ood_test:'проверка вне распределения'};
  return rows.map(row=>{
    const scene=row?.intent?.snapshot, stations=scene?.config?.stations;
    return [row?.family_id, Object.hasOwn(split,row?.split)?split[row.split]:row?.split,
      row?.instances!=null&&`сеансов ${row.instances}`,scene?.horizon_s!=null&&`${scene.horizon_s} с`,
      Array.isArray(stations)&&stations.map(s=>s?.station_id).filter(Boolean).join(', ')].filter(Boolean).join(' · ');
  });
}
