import {engineOptions} from '../forms/module-model.js';
import {readableName} from '../presentation.ts';
import type { FormCatalogue } from '../forms/input-contracts.ts';

/** Presentation of declared provider capabilities; this never evaluates dynamics. */
export function twinConnection(scene: Record<string, any> | undefined, catalogue: FormCatalogue, objectId?:string) {
  const jointStation=scene?.scenario==='svlbi' && scene?.config?.ground_drive?.engine==='antenna' && objectId?.startsWith('station:');
  const selected = jointStation ? 'antenna' : scene?.profile?.twin;
  const twin = engineOptions(catalogue.engines.filter(engine => engine.kind === 'twin'
    && engine.scenarios.includes(jointStation?'antennaarray':scene?.scenario))).find(option => option.value === selected);
  const scheduler = catalogue.engines.find(engine => engine.kind === 'scheduler'
    && engine.plugin_id === scene?.profile?.scheduler && engine.scenarios.includes(scene?.scenario));
  const capabilities = scheduler?.capabilities ?? {};
  const model = twin?.label ?? (selected ? readableName(selected, 'Модель') + ', недоступен' : 'Не выбран');
  let oracle = 'L2: подключение оракула длительности не заявлено выбранным планировщиком.';
  if (capabilities.physical_checks === false) oracle = 'L2: физическая проверка отключена; длительности не подтверждены двойником.';
  else if (capabilities.external_durations === true) {
    if (scheduler?.plugin_id === 'gds' && scene?.scenario === 'antennaarray' && capabilities.external_dynamics_adapter === false)
      oracle = 'L2: времена наведения антенн получает из общей кинематики planner. Замена модуля L3 не заменяет этот оракул автоматически.';
    else if (capabilities.selected_twin === true)
      oracle = 'Обмен L2 с внешним двойником: планировщик использует его как оракул длительности и допустимости перехода из заданного состояния.';
    else oracle = 'L2: внешний расчёт длительности поддержан; связь именно с выбранным L3 должна быть объявлена провайдером.';
  }
  if(jointStation && scheduler?.plugin_id==='gds')
    oracle='GDS проверяет тот же набор сканов. SOAP рассчитывает движение аппарата, а модель antenna — готовность наземных осей к началу каждого скана.';
  return { model, available: !!twin, oracle };
}
