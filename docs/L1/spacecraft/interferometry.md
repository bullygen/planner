# Параметры сеанса космической РСДБ

Переменные пачки связываются с первой научной целью через `goal_id`.
`svlbi_scan_count` оставляет начальную часть заданного пула сканов вместе с
необходимыми обслуживанием и калибровками. `svlbi_scan_duration` меняет
длительность сканов, `svlbi_gap_duration` — межскановый интервал.

`svlbi_receiver_mode` выбирает описанный пользователем режим: диапазоны,
цифровые потоки, мощность и обслуживание. Калибратор имеет отдельный контракт
для каждого режима. Частота радионаблюдений не используется вместо темпа записи.

`svlbi_batch_priority` задаёт порядок целых пачек одной группы `order_id`.
Меньшее значение идёт раньше; пачка перемещается вместе со своим источником,
наведением и калибровками. Окна и условия перехода проверяются L2 и L3.

```python
variables = [
    {"kind": "svlbi_scan_count", "goal_id": anchor, "type": "int", "bounds": [1, 3]},
    {"kind": "svlbi_receiver_mode", "goal_id": anchor, "type": "int",
     "choices": ["low", "high"], "bounds": [0, 1]},
]
```

`anchor`, режимы и исходный пул целей должны существовать в задаче.
Защищённые действия и прошлое не изменяются этими переменными.

## Python API

| Модуль | Определения в исходном коде |
| --- | --- |
| [plugins.outer.svlbi_decisions](../../../src/mission_planner/plugins/outer/svlbi_decisions.py) | `batch_members`, `require_unprotected`, `SvlbiBatchTiming` |
| [plugins.outer.svlbi_structure](../../../src/mission_planner/plugins/outer/svlbi_structure.py) | `SvlbiBatchCount` |
| [plugins.outer.svlbi_receivers](../../../src/mission_planner/plugins/outer/svlbi_receivers.py) | `SvlbiReceiverMode` |
| [plugins.outer.svlbi_order](../../../src/mission_planner/plugins/outer/svlbi_order.py) | `groups`, `SvlbiBatchOrder` |

Ссылка на модуль открывает исходное определение для сверки реализации.

[Навигация по руководству](../../README.md) · [Примеры для блокнота](../../TUTORIALS.md).
