# Выбор источников и состава наземной сети

Внешний поиск L1 изменяет постановку отдельного варианта: какой источник
наблюдать, какие станции включить и какие времена предпочесть. Затем
обычные L2 и L3 строят расписание и проверяют его физическое исполнение.
Такой выбор можно исследовать по критериям расписания и движения без
генерации научных данных. Для точности ПВЗ нужны отдельные научные входы
и полная ARIADNA.

В программе разделены три операции: предложить кандидатов наблюдений,
создать из них задачу и перебрать явно разрешённые варианты. Предложение
не удостоверяет видимость, достаточность времени перенаведения или
научную ценность источника.

## `propose_scan_intents(...)` — предложения наблюдений

```python
propose_scan_intents(
    scenario, *, source_ids, station_ids, start_s, end_s, cadence_s,
    duration_s, flexibility_s, seed, max_candidates=2000,
)
```

| Аргумент | Смысл |
| --- | --- |
| `source_ids` | Непустой список разных ID источников, из которого делается равномерный выбор |
| `station_ids` | Предлагаемый состав сети; физическая согласованность проверяется позже |
| `start_s`, `end_s` | Интервал предложений внутри горизонта, с |
| `cadence_s` | Положительный шаг предпочтительных начал, с |
| `duration_s` | Положительная требуемая длительность, с |
| `flexibility_s` | Неотрицательная свобода сдвига вокруг предпочтительного начала, с |
| `seed` | Неотрицательное целое зерно в диапазоне 64-битного беззнакового числа |
| `max_candidates` | Положительный предел количества предложений |

Начала и количество предложений определяются формулами

$$
t_i=t_0+i\Delta t,\qquad
N=\max\left(0,\left\lfloor\frac{t_1-t_0-T}{\Delta t}\right\rfloor+1\right).
$$

Число должно быть от одного до `max_candidates`; иначе возникает
`ANTENNA_CANDIDATE_BUDGET`. Выбор источников независим и воспроизводим
для заданного `seed`; он не использует поток или предварительную
оценку точности ПВЗ для скрытого ранжирования.

Возвращается список словарей с `candidate_id`, `source_id`, `station_ids`,
`preferred_start_s`, `duration_s`, `flexibility_s`, `optional=True`.
Шаг предложений не гарантирует такой же темп реально исполненных наблюдений.

<!-- example: runnable antenna_candidate_proposals -->
```python
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.scenarios.antenna.antenna_candidates import propose_scan_intents

scene = demo_intent(scan_count=2).scenario
options = dict(
    source_ids=[s['source_id'] for s in scene.config['sources']],
    station_ids=[s['station_id'] for s in scene.config['stations']],
    start_s=60, end_s=280, cadence_s=60, duration_s=25,
    flexibility_s=10, seed=7, max_candidates=5,
)
first = propose_scan_intents(scene, **options)
assert first == propose_scan_intents(scene, **options)
assert [row['preferred_start_s'] for row in first] == [60, 120, 180, 240]
assert all(row['optional'] for row in first)
print([row['source_id'] for row in first])
```

## `candidate_intent(template, catalogue, requests, proposal=None)`

`template` — антенный `ExperimentIntent` с параметрами станций, физическими
моделями и горизонтом. `catalogue` — `DataProduct` формата
`icrf3-sources-1.0` с источниками и ссылкой на исходный файл.
`requests` — непустой список предложений из предыдущей функции либо
явно составленных записей того же вида.

Здесь проверяются ID источников, их включённость, разные существующие
станции, минимальный состав сети, диапазон длительностей и совместимость
с сеткой. Время, длительность и свобода сдвига должны лежать на сетке
`scenario.time_quantum_s`.

Для предпочтительного начала p, длительности T и свободы f окно цели равно

$$
[\max(0,p-f),\ \min(H,p+T+f)).
$$

Можно дополнительно задать `priority` и `optional`; по умолчанию они
равны 1 и `True`. Старые свободные цели шаблона заменяются новым списком,
а исходный объект остаётся неизменным. Созданная задача не сохраняет
старое `initial_schedule` и не наследует подтверждение исполнения.

Шаблон с фиксированными блоками или прошлым для этой операции не подходит:
сначала создаются кандидаты, затем добавляются блоки. Ссылки ограничений
шаблона также должны соответствовать новому составу целей.

В следующем примере каталог содержит явно синтетические направления
учебного шаблона. Формат совместим с антенной задачей, но происхождение
не выдаётся за официальный каталог ICRF3.

<!-- example: runnable antenna_candidates_from_declared_catalogue -->
```python
import json
from tempfile import TemporaryDirectory
from mission_planner.scenarios.antenna.antennaarray import demo_intent
from mission_planner.scenarios.antenna.antenna_candidates import candidate_intent
from mission_planner.scenarios.data_products import antenna_catalogue
from mission_planner.storage.local_project_store import ProjectStore

original = demo_intent(scan_count=1)
before = original.fingerprint()
rows = original.scenario.config['sources']
with TemporaryDirectory() as temporary:
    store = ProjectStore(temporary)
    project = store.create('candidate-catalogue')
    artifact = store.put_artifact(project.name, json.dumps(rows).encode(),
        role='declared-directions', media_type='application/json')
    catalogue = antenna_catalogue(name='synthetic-directions', artifact=artifact, sources=rows,
        provenance={'source_kind': 'synthetic', 'source_ref': 'demo_intent'})
    request = {'candidate_id': 'candidate', 'source_id': rows[0]['source_id'],
        'station_ids': [s['station_id'] for s in original.scenario.config['stations']],
        'preferred_start_s': 60, 'duration_s': 25, 'flexibility_s': 15}
    candidate = candidate_intent(original, catalogue, [request])
    goal = candidate.goals.get('candidate')
    assert goal.optional
    assert (goal.windows[0].start_s, goal.windows[0].end_s) == (45, 100)
    assert candidate.initial_schedule is None
assert original.fingerprint() == before
```

Для реального текстового ICRF3 S/X используется
`planner.run_task(project_or_intent, task='import_icrf3', file_path=...)`.
Файл читается из `files` текущего `ProjectStore` и сохраняется как исходный
материал каталога. Модуль не скачивает его при каждой оценке расписания.

В общем API создание кандидатов вызывается так:

```python
planner.run_task(intent, task='generate_antenna_candidates',
                 catalogue_name=..., scan_intents=...)
```

Вместо `scan_intents` можно передать `proposal` с аргументами
`propose_scan_intents`; одновременно оба способа не задаются.
Подготовка каталогов на практике показана в
[соответствующем учебном файле](../../../tutorials/antenna/05_antenna_catalogue.py).

## Дискретные переменные `source_choice` и `station_subset_choice`

Переменная задаётся словарём `kind`, `goal_id`, `type='int'`, `bounds`
и `choices`. Число в поисковом векторе обозначает индекс варианта,
а не код станции или численное значение прямого восхождения.

| `kind` | Элемент `choices` |
| --- | --- |
| `source_choice` | ID источника из конфигурации |
| `station_subset_choice` | Список разных ID станций, достаточный по минимальному составу |

`DecisionCodec(intent, variables).decode(vector)` создаёт самостоятельную
копию задачи и применяет выбор. Для целочисленного типа значение округляется
к целому, затем предметный обработчик проверяет выбранный вариант.
Переменная поиска должна иметь ненулевой диапазон границ; постоянное
значение проще задать непосредственно в цели.

Низкоуровневая функция `apply_candidate_choice(intent, spec, value)`
изменяет переданную задачу на месте. Обычно её вызывает обработчик
`AntennaChoice` внутри `DecisionCodec`, который уже создал независимую копию.

После успешного L2 `repaired(...)` возвращает индекс фактического источника
или состава. Если цель пропущена, сохраняется запрошенное значение.
Выбор L2 вне объявленного списка не обрезается в допустимый индекс:
возникает `REPAIRED_DECISION_OUTSIDE_BOUNDS`.

<!-- example: runnable antenna_discrete_choices -->
```python
from runpy import run_path
from mission_planner.plugins.outer.optimization.nsga import DecisionCodec

intent, variables = run_path('tutorials/antenna/17_network_search_example.py')['inputs']()
before = intent.fingerprint()
variant = DecisionCodec(intent, variables).decode([1, 1])
goal = variant.goals.get_items()[0]
assert goal.target_id == variables[0]['choices'][1]
assert goal.resources == variables[1]['choices'][1]
assert len(goal.resources) == 4
assert intent.fingerprint() == before
```

Четвёртая станция примера имеет отдельные явно заданные синтетические
координаты. Декодирование выбора не запускает научные измерения и не
считает выбранный состав физически пригодным до L2/L3.

## Критерии без научной генерации

Каждый критерий в `config['objectives']` имеет `name`, `source`, `metric`,
`direction` и `unit`. Имя — подпись результата; источник и метрика
определяют, откуда берётся число.

| Источник | Пример | Что измеряется |
| --- | --- | --- |
| `planning` | `scheduled_time_s` | Суммарное время выбранных видов действий |
| `planning` | `resource_time_s` | Суммарное время участия ресурсов |
| `planning` | `target_count` | Число разных источников в выбранных действиях |
| `execution` | `total_slew_path_deg` | Сумма физических путей осей по подтверждённому исполнению |
| `execution` | `max_network_slew_time_s` | Наибольшее время перехода всей участвующей сети |
| `execution` | `total_network_slew_time_s` | Сумма сетевых времён переходов |

Для сетевых сканов время участия ресурсов равно

$$
T_{\mathrm{stations}}=\sum_i N_i T_i.
$$

Оно не является числом независимых измерений. Путь осей в градусах
также не заменяет энергию: для этого потребовалась бы модель моментов
и электропривода. При недопустимом исполнении отсутствие движений
не становится искусственным выигрышем по стоимости.

Минимальный пример поиска сравнивает увеличение участия станций
с уменьшением суммарного пути осей. Научный профиль остаётся выключенным.

<!-- example: runnable antenna_network_multiobjective_search -->
```python
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from mission_planner.app.manipulator import MissionPlanner
from mission_planner.domain import MissionProject

intent, variables = run_path('tutorials/antenna/17_network_search_example.py')['inputs']()
assert not intent.scenario.profile.observation and not intent.scenario.profile.science
project = MissionProject(name='network-search')
project.add_item(intent)
with TemporaryDirectory() as directory:
    planner = MissionPlanner(project, run_directory=Path(directory))
    result = planner.optimize(intent, variables=variables,
        population=4, generations=1, mode='pareto')
    assert result.results['feasible_count'] > 0
    assert result.results['front']
    for member in result.results['front']:
        assert member['objective_units'] == {'station_exposure': 's', 'axis_path': 'deg'}
        print(member['objectives'])
```

Полученный фронт относится только к рассмотренным вариантам. Одно поколение
не является доказательством глобальной оптимальности или исследовательским
сравнением алгоритмов. Временный каталог используется для самостоятельного
примера; для исследования нужен сохраняемый каталог оценок.

Один вариант доминирует над другим, если не хуже по всем выбранным
критериям и лучше хотя бы по одному. Изменение направления `min/max`
меняет смысл предпочтения, а не физическую единицу величины.
О полном составе результата и продолжении поиска — в
[общей главе оптимизации](../optimization/search.md).

## Когда подключать показатели ПВЗ

Чтобы ранжировать варианты по точности ПВЗ, нужны профили `eop`/`fisher`,
полная ARIADNA, её локальные файлы, параметры станций, источников и шумов.
Увеличение состава сети в таком опыте требует обновить все связанные
научные входы, а не только добавить ID в `resources`.

Выбор `station_subset_choice` меняет участников цели, сохраняя общий
список `config['stations']`. Генератор ПВЗ объявляет часы и атмосферные
неизвестные по этому общему списку. Неучаствующая станция может оставить
неопределимые параметры; это отражается в ранге всей объявленной задачи.
Состав научного канала, опорная станция часов и его априорные условия
должны соответствовать исследуемой постановке.

Показатели `sigma_xp_rad`, `sigma_yp_rad`, `sigma_ut1_s` доступны
через `source='science'` с единицами `rad`, `rad`, `s` соответственно.
При явных априорных ограничениях это апостериорные ошибки. Они не
заменяют отдельно публикуемые ранг данных и определимость по наблюдениям.
Больше станций или лучшее покрытие неба сами по себе не доказывают
восстановимость всех часов, атмосферных параметров и ПВЗ.

[Глава ПВЗ](../../L4_science/astrometry/eop.md) содержит работающий пример полной
внешней модели и сравнение с априорными ограничениями и без них.
Время готовности продукта с учётом передачи и коррелятора остаётся
отдельной задачей: число сканов за сутки не заменяет эту задержку.

Исходники: [кандидаты](../../../src/mission_planner/scenarios/antenna/antenna_candidates.py),
[обработчик выбора](../../../src/mission_planner/plugins/outer/antenna/antenna_decisions.py),
[общий кодек и поиск](../../../src/mission_planner/plugins/outer/optimization/nsga.py),
[критерии движения](../../../src/mission_planner/plugins/outer/antenna/minimum_slew.py).
