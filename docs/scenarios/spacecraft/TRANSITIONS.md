# Проверка переходов L2 ↔ L3

[Космический аппарат](README.md) · [КРСДБ](../svlbi/README.md)

Контракт относится к космическому сегменту `spacecraft` и `svlbi`.
Наземный антенный twin использует собственную кинематику.
Общий интерфейс симулятора остаётся `SimulatorRequest` → `SimulationResult`;
SOAP поддерживает только `validate` и `propagate`. Отдельной нативной операции
`check_transition` и восстановления checkpoint в SOAP нет.

## Полная проверка перехода L2

`plugins.scheduler.spacecraft_callbacks.SpacecraftCallbacks` подключает к GDS
провайдеры длительности и перехода. Они вызывают `SoapTwin`, который обращается
к существующему `SoapAdapter` и далее `SoapSimulator`. Прямого вызова
внутреннего C++ `Control::getMinSlewTime` приложение не делает.

Входы — снимок сценария, цели, ранее исполненный prefix и заданная сетка
`config.transition.duration_grid_s`. Состояние GDS хранит журнал
`[1, goal_index, start_s, duration_s, ...]`; отрицательный индекс обозначает
созданное перенаведение. Это описание последовательности, не состояние
внутреннего интегратора SOAP.

При новой пробе воспроизводится весь prefix от исходных эпохи и начальных
условий: ориентации, угловой скорости, скоростей маховиков и остальных полей
`soap_payload`. Меняются длительность проверяемого горизонта и команды.
Путь орбиты берётся из исходного payload либо закреплённого `prepared_orbit`.
Стандартный `mm.json` располагается в
`$MISSION_PLANNER_DATA/system/simulators/soap/Files/mm.json`;
в контейнере это `/data/system/simulators/soap/Files/mm.json`.
Исходный JSON не изменяется.

Нулевой переход разрешён только при совпадении фактической ориентации
с целью в пределах `pointing_tolerance_rad` и допустимой конечной скорости
`transition.angular_rate_tolerance_rad_s`. Иначе перебираются положительные
сроки из явной сетки. Первый подтверждённый срок является результатом поиска
на этой сетке, а не доказанным непрерывным минимумом.

Положительный результат требует полного успеха `SoapTwin`, включая
ресурсный баланс, пределы маховиков, геометрию, наведение и зависимости
действий. Ошибка ресурса не становится структурно допустимым планом.
Найденный slew сохраняется явным действием; последующий repair не должен
удвоить его. Известный срок, не помещающийся перед наблюдением, отклоняется
без ещё одного вызова SOAP.

`max_native_evaluations` ограничивает число проб одной задачи. Исчерпание
возвращает `COMPUTE_BUDGET`: допустимость не установлена. Компиляция доменов
по состоянию `[0]` возвращает только номинальную длительность действия с
пометкой о необходимости последующей физической проверки; это не сертификат
перенаведения для каждого слота.

Полный пользовательский JSON `check_transition` из §19 КРСДБ со свободным
`state/from_target/to_target/earliest_start_utc` и
`constraints.required_momentum_margin` ещё не реализован. Указание неизвестного
поля в JSON не включает такую проверку. Текущая модель использует исходный
физический payload, причинный prefix и штатные hard limits; произвольный
дополнительный запас момента не объявляется проверенным. Контракт
`spacecraft-transition-check-1.0` с dynamic margins и необходимыми
вспомогательными действиями также остаётся открытым.

## Проверка конечного наведения

`plugins.twin.soap_twin.SoapTransitionOracle.probe` — низкоуровневый Python
helper для диагностики конечного quaternion. Его `feasible` означает
успех native расчёта и достижение ориентации в пределах допуска.
Ответ всегда содержит `check_level="native_endpoint_pointing"` и
`physical_transition_confirmed=false`: одного quaternion недостаточно для
проверки ресурсов, конечной угловой скорости и всей физики перехода.
Для планирования используется полный путь предыдущего раздела.

На целевом вычислительном сервере с установленным SOAP:

```python
import json
import os
from pathlib import Path
from mission_planner.plugins.twin.soap_adapter import SoapAction, SoapSimulator
from mission_planner.plugins.twin.soap_adapter.cache import CachedSoapSimulator
from mission_planner.plugins.twin.soap_twin import SoapTransitionOracle

root = Path(os.environ.get("MISSION_PLANNER_DATA", "data")) / "system/simulators/soap"
payload = json.loads((root / "Files/mm.json").read_text())
backend = SoapSimulator(root=root, auto_update=False)
cache = CachedSoapSimulator(backend, root / "transition-cache")
oracle = SoapTransitionOracle(cache)
report = oracle.probe(
    payload, [SoapAction.stop(0.0, 1.0)], payload["spacecraft"]["quaternion"],
    start_s=1.0, duration_grid_s=[10.0, 30.0, 60.0],
    tolerance_rad=1e-4, timeout_s=120.0,
)
```

Числа выше — пример вызова, не параметры аппарата или принятый допуск.
Выберите сетку и команды, совместимые с шагом интегратора, output_step,
орбитальным файлом и режимами конкретного входа.

`start_s` отсчитывается от исходной эпохи; все команды prefix должны закончиться
не позже него. Каждый propagate заканчивается ровно в
`start_s + duration_s` текущей пробы. Исходный многосуточный `simulation.interval`
не расширяет короткую пробу, эпоха и начальные условия сохраняются.
Невалидные времена, пустая сетка, будущая команда prefix или неверный целевой
quaternion дают `TRANSITION_PROBE_INVALID` до backend.

Успешный ответ содержит `probe_end_s`, `duration_s`, `pointing_error_rad`,
`tried_count`, native result с run ID/версией/артефактами и `certificate` как
идентификатор конкретной пробы. Он не заменяет паспорт файлов или физический
сертификат. При неподтверждённой сетке возвращается `tried` и причина.

## Кэш и ошибки

Внутри одного L2 поиска `SpacecraftCallbacks` переиспользует точный prefix:
нормализованные индексы GDS, времена, горизонт и контекст параллельных действий.
Новый поиск создаёт новый экземпляр. Внешние входы расчёта должны оставаться
неизменными.

Низкоуровневый `SoapTransitionOracle` не имеет отдельного кэша результатов.
Для повторов между запросами передайте `CachedSoapSimulator`, как в примере.
Он проверяет подготовленные входы, содержимое файлов орбиты/геометрии,
исполняемый файл, версии адаптера и hashes всех сохранённых выходов.
Изменение содержимого по прежнему пути или повреждение telemetry создаёт
новый запуск. `cache.enabled=False` явно отключает повторное использование.

TIMEOUT, CANCELLED, INPUT_INVALID и FAILED не кэшируются. Helper прекращает
перебор с `search_complete=false`: это отказ вычисления, не доказательство
невозможности перехода. Неверный/отсутствующий конечный quaternion при
успешном статусе даёт `OUTPUT_INVALID`; он не нормализуется молча в успех.
Параметр `cancelled` передаёт callback существующему runner; отмена до первой
пробы не запускает процесс.

`tests/test_soap_request_contract.py` проверяет границу пробы, неизменность
payload, отмену, статусы и реальное прохождение через adapter/cache с
подставным executable, который пишет две строки. Проверки cache в
`tests/adapters/soap/test_simulator_history.py` дополнительно меняют входы,
binary и выходные файлы. `tests/test_spacecraft_scheduler.py` проверяет
причинный prefix, короткую сетку, ресурсы, бюджет и локальный repair с
протокольным L3. Эти проверки не запускают настоящую физическую миссию.
