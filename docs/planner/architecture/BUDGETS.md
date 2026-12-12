# Бюджет локального вычисления

`compute_budget` ограничивает затраты вычислителя. Горизонт сеанса задаёт длительность моделируемого движения и может отличаться от времени расчёта. Ограничения аппарата, антенны, бортовой памяти и линии связи задайте в физических входах.

## Поля бюджета задания

| Поле | Смысл и единица |
| --- | --- |
| `wall_time_s` | Реальное время выполнения, секунды |
| `cpu_time_s` | Накопленное процессорное время, секунды |
| `rss_bytes` | Предел наблюдаемой суммы RSS процессов задания, байты |
| `cpu_count` | Число доступных CPU для процесса и настроек вычислительных библиотек |
| `simulator_calls` | Предел запусков, учитываемых через общий счётчик симулятора; допускается ноль |
| `cancel_grace_s` | Время на штатное завершение после запроса паузы/отмены |

CPU-время и прошедшее время различаются при параллельной работе и ожидании ввода-вывода. Лимит памяти не резервирует память. `simulator_calls` считает вызовы модели. Один вызов может включать много шагов интегратора. Для сравнения моделей измеряйте также время и память.

```json
{"compute_budget": {"cpu_count": 1, "rss_bytes": 536870912,
 "wall_time_s": 40, "cpu_time_s": 40, "simulator_calls": 60}}
```

При исчерпании бюджета времени или числа запусков APS возвращает
`0212_COMPUTE_BUDGET_EXHAUSTED`. Оценка ансамбля и восстановления плана
прерывается. Прерванный расчёт не входит в вероятность отказа прибора.

## Счётчик вызовов и продолжение

`RuntimeBudget` проверяет прошедшее время и общий счётчик вызовов внутри
вычисления. `consume_simulator_call()` учитывает следующий запуск до него.
Состояние счётчика сохраняется. Поэтому создание нового объекта контроля
в том же каталоге не обнуляет уже израсходованную квоту.

<!-- example: runnable computation_call_budget -->
```python
from pathlib import Path
from tempfile import TemporaryDirectory
from planner.runtime.compute_budget import RuntimeBudget
from planner.errors import PlannerError

limits = {'wall_time_s': 20., 'cpu_time_s': 20., 'rss_bytes': 512 * 1024**2,
          'cpu_count': 1, 'simulator_calls': 1, 'cancel_grace_s': 1.}
with TemporaryDirectory() as directory:
    budget = RuntimeBudget(Path(directory), limits)
    budget.consume_simulator_call()  # Проверка счётчика; симулятор здесь не запускается.
    restored = RuntimeBudget(Path(directory), limits)
    try:
        restored.consume_simulator_call()
    except PlannerError as error:
        assert error.code == '0212_COMPUTE_BUDGET_EXHAUSTED'
    else:
        raise AssertionError('Квота не должна обнуляться')
```

Объект бюджета сам по себе не выделяет CPU/RAM и не создаёт cgroup. Серверная политика и наблюдение за процессами описаны в [приложении](../../app/deployment/RESOURCES.md).

[Python API](API.md), [Примеры](../TUTORIALS.md).
