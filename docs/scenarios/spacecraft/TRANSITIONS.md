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

## Публичный JSON перехода

`plugins.scheduler.spacecraft_transition_api` предоставляет
`transition_request(...)`, `check_transition(request, twin=...)` и схемы
`spacecraft-transition-check-1.0` / `spacecraft-transition-result-1.0`.
Схемы входят в wheel. Запрос содержит исходный `ExperimentIntent`, точный
`prefix` с `prefix_ref=SHA-256`, `state.time` в UTC, необязательное ожидаемое
состояние, цель/quaternion, выделенный срок и options `mode=prefix_replay`.
Опциональные `from_target`, `to_target`, `earliest_start_utc` проверяются
на согласованность. Python код из JSON не импортируется.

Для ненулевого старта префикс обязателен и заканчивается не позже старта.
Он воспроизводится от исходных epoch/state; `state.expected` является
проверяемым утверждением, а не подменой начального состояния native процесса.
Неверный hash, будущие действия, другая модель или ненормированный quaternion
отклоняются до L3. Запрос не запускает оставшуюся миссию за концом перехода.

Для сохранённых `intent`, `prefix` и настроенного `planner`:

```python
report = planner.run_task(
    intent, task="check_spacecraft_transition", goal_id="target-goal",
    start_epoch="2026-01-01T00:00:10Z", requested_duration_s=120.,
    prefix_name=prefix.name,
    required_momentum_margin={"value": 0.1, "unit": "1"},
)
```

Значения примера выбираются под собственную задачу; этот фрагмент не является
выполненным native прогоном. Используются общий `run_task` и очередь worker,
новой операции MSB или HTTP route нет. Результат — версионируемый `DataProduct`.

Ответ различает `VALID`, `INVALID`, `UNKNOWN`, содержит `start_state`,
`end_state`, единицы, `start_epoch`, `prefix_ref`, `requested_duration`,
`realized_duration`, `required_duration`, `measurement_source`, покомпонентные
запасы, issues и фактический `binary_hash` из паспорта вызова.
`duration_s` при успехе — проверенный выделенный срок; `realized_duration` —
сообщённый native срок успешного действия, не доказанный минимум.
При неуспехе сообщённый требуемый срок не выдаётся за исполненную длительность.
Превышение allocation передаётся в `DynamicConstraintFeedback.realized_durations`
и штатный GDS repair, с округлением резерва вверх на базовую сетку.

Запас задан либо в N m s/совместимой единице, либо в `1`/процентах от предела
каждого ротора. Проверяются все роторы, начальное состояние и доступные
отсчёты перехода; недостающая компонента даёт UNKNOWN. Это проверка на сетке,
не доказательство непрерывной границы. Неполная telemetry, вычислительный
сбой, отсутствующий паспорт binary или несогласованное состояние не дают VALID.

При успехе дополнительные действия не требуются для данной проверенной
пробы. При отказе `required_auxiliary_actions=null`: непроверенная разгрузка
не выдумывается. Её поиск остаётся задачей существующего L2 momentum scheduler.
Ответ всегда требует последующей проверки полного плана. Финальный
`check_schedule(..., dynamics=True)` вызывает `SoapTwin.recheck_full_plan`:
дисковый cache обходится на отдельной копии wrapper, общая настройка не меняется.

Числа `OutputInfo` сохраняют точность native текстового формата. В закреплённом
`integrator.cpp` вызов `std::setprecision(17)` не применён к потоку `outputinfo`;
это обнаружено чтением, отдельный native reproducer не выполнялся. Если
округлённый DURATION нельзя сопоставить с командой в пределах 1 µs, проверка
остаётся неподтверждённой.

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
Ключ включает модель, epoch/ориентацию, все goals/config/prefix, binary, адаптер
и фактические Files/libs. Изменение входа внутри поиска очищает Python cache
и останавливает задачу с `PROVENANCE_INPUT_CHANGED`: внутренний cache GDS
также мог видеть прежний вход. Новый поиск создаёт новый экземпляр.
Пользовательский twin без `transition_cache_identity`/`provenance_inputs`
не получает memoization физического результата.

Низкоуровневый `SoapTransitionOracle` не имеет отдельного кэша результатов.
Для повторов между запросами передайте `CachedSoapSimulator`, как в примере.
Он проверяет подготовленные входы, содержимое файлов орбиты/геометрии,
исполняемый файл, версии адаптера и hashes всех сохранённых выходов.
Опись всех Files/libs входит в ключ, даже если конкретный файл не выбран
текущим payload.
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

`tests/test_transition_api.py` проверяет JSON/MSB, ожидаемое состояние,
длительности→repair, покомпонентные запасы, invalidation и fresh full rollout.
Локальная проверка установленного wheel: 147 tests, runtime/RECORD и HTTP
на пустом проекте; [реестр W02](../../research/IMPLEMENTATION_LEDGER.md).
Модели в тестах явно подставные; подтверждение реальной динамики SOAP отдельно.
