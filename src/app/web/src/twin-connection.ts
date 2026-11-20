import type { FormCatalogue } from './input-contracts.ts';

/** Presentation of declared provider capabilities; this never evaluates dynamics. */
export function twinConnection(scene: Record<string, any> | undefined, catalogue: FormCatalogue) {
  const selected = scene?.profile?.twin;
  const twin = catalogue.engines.find(engine => engine.kind === 'twin' && engine.plugin_id === selected
    && engine.scenarios.includes(scene?.scenario));
  const scheduler = catalogue.engines.find(engine => engine.kind === 'scheduler'
    && engine.plugin_id === scene?.profile?.scheduler && engine.scenarios.includes(scene?.scenario));
  const capabilities = scheduler?.capabilities ?? {};
  const model = twin ? (twin.capabilities?.title ?? twin.name ?? selected) : selected ? `${selected} · недоступен` : 'Не выбран';
  let oracle = 'L2: подключение оракула длительности не заявлено выбранным планировщиком.';
  if (capabilities.physical_checks === false) oracle = 'L2: физическая проверка отключена; длительности не подтверждены двойником.';
  else if (capabilities.external_durations === true) {
    if (scheduler?.plugin_id === 'gds' && scene?.scenario === 'antennaarray' && capabilities.external_dynamics_adapter === false)
      oracle = 'L2: времена наведения антенн получает из общей кинематики planner. Замена модуля L3 не заменяет этот оракул автоматически.';
    else if (capabilities.selected_twin === true)
      oracle = 'L2 ↔ внешний двойник: планировщик использует его как оракул длительности и допустимости перехода из заданного состояния.';
    else oracle = 'L2: внешний расчёт длительности поддержан; связь именно с выбранным L3 должна быть объявлена провайдером.';
  }
  return { model, available: !!twin, oracle };
}
