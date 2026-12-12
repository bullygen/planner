import type { FormCatalogue } from '../forms/input-contracts.ts';
import { twinConnection } from './twin-connection.ts';

export default function TwinConnectionHelp({ scene, catalogue }: { scene?: Record<string, any>; catalogue: FormCatalogue }) {
  const info = twinConnection(scene, catalogue);
  return <div className="twin-connection" role="note" aria-label="Подключение цифрового двойника">
    <p><strong>Внешний цифровой двойник динамики: {info.model}</strong></p>
    <p>L3: исполнение действий и состояние носителя. Модель подключается из установленного провайдера planner; интерфейс её не вычисляет.</p>
    <p>{info.oracle}</p>
    <small>Оракул получает состояние и контекст перехода. Поддержка в каталоге не подтверждает наличие внешнего runtime или успешный физический расчёт. Модель измерений прибора задаётся отдельно в L4.</small>
  </div>;
}
