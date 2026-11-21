# Радиометрия одиночного телескопа

Радиометрический расчёт отвечает на вопрос, с какой ошибкой можно оценить
плотность потока источника по пригодным экспозициям. Одного факта выполнения
цели недостаточно: нужны чувствительность приёмника, используемая полоса,
число независимых поляризаций и модель ошибок. При увеличении времени
тепловая ошибка уменьшается, но общая калибровочная погрешность может
оставить предел, который повторными наблюдениями не преодолеть.

`RadiometerObservationEngine` получает исполнение аппарата и создаёт
синтетические измерения. `RadiometerScienceEngine` оценивает постоянный
поток каждой объявленной пары «источник — диапазон» с полной ковариацией.
Приоритет цели не входит в матрицу чувствительности и не заменяет
физическую информацию измерения.

## Модель сигнала и её границы

Каждый источник считается неполяризованным, неразрешённым и постоянным
в пределах опыта. Фоновая составляющая известна и вычтена, системный шум
зафиксирован для выбранного рабочего режима. В модели нет автоматического
оценивания неизвестного фона, спектрального наклона, переменности источника
или нелинейного усиления приёмника.

Для независимых пригодных измерений одного потока:

$$
y_i=S+\varepsilon_i,\qquad
\sigma_{\mathrm{th},i}=\frac{\mathrm{SEFD}}
 {\eta\sqrt{n_{\mathrm{pol}}B\,t_i}}.
$$

Поток и SEFD измеряются в янских, B — в герцах, время — в секундах.
`t_i` соответствует пригодной экспозиции, а не полной длине запрошенного
наблюдения. Величина SEFD уже задаёт рабочую чувствительность системы;
генератор не выводит её из диаметра зеркала или названия диапазона.

Для нескольких пар «источник — диапазон» используется вектор постоянных
потоков. В строке матрицы чувствительности стоит единица только в столбце
измеряемой пары:

$$
y=A x+\varepsilon,\qquad
 A_{ij}=\begin{cases}1,&\text{измерение }i\text{ относится к паре }j,\\
                     0,&\text{иначе},\end{cases}
\qquad \operatorname{Cov}(\varepsilon)=C.
$$

Одинаковый источник в разных диапазонах даёт разные неизвестные потоки.
Спектральная связь между ними не предполагается. Времена и мощности аппарата
рассчитывает L3; радиометрический модуль использует его результат.

## Подключение и самостоятельный сквозной пример

Для сценария `spacecraft` выбираются
`profile.observation='radiometer_observation'` и
`profile.science='radiometer_gls'`. Научные входы помещаются в
`scenario.config['science']['radiometer']`.

[Учебная фабрика](../../../../tutorials/spacecraft/15_radiometer_example.py)
готовит одну экспозицию длительностью 4 с. Она сохраняет динамику внешнего
SOAP и задаёт синтетические приборные характеристики: SEFD 1000 Ян,
полосу 1 МГц, одну поляризацию, эффективность 1 и поток 5 Ян.
Она также явно описывает цифровую запись. Радиополоса и скорость записи
остаются разными настройками.

Пример запускается из корня репозитория. Нужны установленный `SoapAdapter`,
собранный SOAP runtime и его входные данные. Он действительно вызывает
симулятор и получает исполнение; характеристики приёмника являются
учебными и не подтверждают реальную аппаратуру.

<!-- example: runnable native_single_dish_radiometry -->
```python
from runpy import run_path
from planner import MissionPlanner
from planner.domain import MissionProject

intent = run_path('tutorials/spacecraft/15_radiometer_example.py')['make_intent']()
project = MissionProject(name='single-dish-radiometry')
project.add_item(intent)
planner = MissionPlanner(project)

plan = planner.check(planner.schedule(intent))
assert plan.status == 'FEASIBLE'
execution = planner.simulate(plan, seed=42)
assert execution.success
data = planner.synthesize(execution, seed=42)
result = planner.infer(data)

assert len(data.records) == 1
assert data.records[0]['exposure_s'] == 4
assert result.metrics['worst_flux_sigma_jy'] == 0.5
assert result.metrics['minimum_expected_snr'] == 10
print('Измеренный поток, Ян:', data.records[0]['flux_measurement_jy'])
print('Оценка и формальная ошибка, Ян:',
      result.inference['estimate'], result.inference['formal_sigma_jy'])
```

Одно измерение одного постоянного потока даёт нулевую остаточную невязку:
оценка совпадает с измерением. Но известный шум приёмника никуда не исчезает.
Формальная ошибка остаётся 0,5 Ян, число степеней свободы равно нулю,
а `reduced_chi_square` не определено. Подгонка одного числа одним параметром
не является измерением нулевого шума.

## Один опорный скан для нескольких измерений

Задайте наблюдение источника (ON) и наблюдение опорного направления (OFF)
обычными целями с разными `target_id`. Оба направления должны иметь параметры
потока в `sources` и пригодные записи в общей полосе. В
`science.radiometer.on_off_pairs` перечислите пары по именам целей, например

```json
[
  {"on_goal": "on-1", "off_goal": "reference", "band": "GP3"},
  {"on_goal": "on-2", "off_goal": "reference", "band": "GP3"}
]
```

L4 использует одно сохранённое измерение опоры в обеих разностях.
При выборе `data_location="ground"` маска доставки применяется также
к опоре. Если пригодной записи OFF нет, зависимые пары попадают в
`excluded`. Несколько пригодных экспозиций одного OFF в одной полосе
требуют раздельных именованных целей для однозначного выбора.

Матрица вычитания содержит в каждой строке коэффициенты +1 у ON
и −1 у соответствующего OFF. Для вектора исходных измерений и их совместной
ковариации результат имеет вид

$$
y=Mx,\qquad C_y=MCM^T.
$$

Например, при независимых исходных шумах корреляция двух разностей с общим
OFF определяется дисперсией этой опоры. В `arrays.raw_observations`
сохраняются исходные измерения и ковариация в Ян². Каждая разность указывает
оба действия и пригодные интервалы. Оцениватель возвращает разность потоков
источника и опорного направления в Ян. Для её перевода в абсолютный поток
нужна отдельная информация о потоке опоры.

Добавьте `--on-off --stages` к команде радиометрического туториала для
запуска с двумя экспозициями источника и общей экспозицией опоры по 4 с.
В этом примере заданы потоки 5 и 2 Ян. Формальная ошибка разности после
объединения двух наблюдений составляет около 0,612 Ян при независимом
тепловом шуме исходных измерений.

## `configuration(scenario)` — научные настройки

Функция из `radiometer_model` возвращает пару `(config, registry)`:
независимую копию настроек и проверенный `ParameterRegistry`.
`schema()` возвращает используемую JSON-схему; конфигурация проверяется
по встроенной схеме и физическим единицам паспорта.

| Поле `science.radiometer` | Что требуется |
| --- | --- |
| `schema_version` | `'single-dish-radiometry-1.0'` |
| `parameter_registry` | Полный словарь [паспорта параметров](../../physics/parameters.md) |
| `receivers` | Словарь настроек по имени диапазона |
| `sources` | Непустой список уникальных пар источник–диапазон и ссылок на их потоки |
| `data_location` | `'acquired'` или `'ground'` |
| `noise` | Явное предположение о независимости либо полная добавочная ковариация |
| `rank_rtol` | Относительный численный порог ранга, строго между нулём и единицей |
| `measurement_assumptions` | Точная метка выбранной модели сигнала |
| `memory_budget_bytes` | Необязательный положительный целый предел памяти |

`measurement_assumptions` имеет фиксированное значение:

```text
unpolarized_unresolved_constant_flux; known_subtracted_baseline; fixed_system_noise_at_operating_point
```

Это описание перечисленных выше допущений, а не свободный комментарий.
Новый физический смысл измерения нельзя включить переименованием этой строки.

`receivers[band]` содержит четыре **идентификатора записей паспорта**:
`sefd`, `bandwidth`, `polarizations`, `efficiency`. Числа читаются функцией
`receiver_values(registry, definition)`, которая возвращает
`sefd_jy`, `bandwidth_hz`, `polarizations`, `efficiency` в согласованных
единицах. Число поляризаций должно быть 1 или 2; положительность SEFD,
полосы и допустимость эффективности проверяются при расчёте шума.

Каждая строка `sources` имеет поля `target_id`, `band`, `flux_parameter`.
Их порядок задаёт порядок оцениваемых параметров. Поток для синтетической
истины читается из паспорта в янских и не может быть отрицательным.
Пара должна ссылаться на объявленный приёмник. Для неизвестных характеристик
или потока измерение не создаётся с подставленным нулём.

<!-- example: runnable radiometer_configuration_api -->
```python
from runpy import run_path
from planner.plugins.science.spacecraft.radiometer_model import (
    configuration, receiver_values, require_memory,
)
from planner.physics.instrumentation.radiometry import radiometer_sigma

intent = run_path('tutorials/spacecraft/15_radiometer_example.py')['make_intent']()
config, registry = configuration(intent.scenario)
receiver = receiver_values(registry, config['receivers']['GP3'])
assert receiver['bandwidth_hz'] == 1e6
assert radiometer_sigma(**receiver, integration_s=4) == 0.5
reservation = require_memory(observations=2, parameters=1, config=config)
assert reservation['estimated_bytes'] <= reservation['memory_budget_bytes']
print(receiver)
```

Здесь создаются и проверяются только входы; SOAP не запускается.
`require_memory` оценивает резерв для плотных массивов до их выделения.
Порог по умолчанию — 256 МиБ, при наличии бюджета задачи применяется
меньший из лимитов. Это оценка требуемого места, а не измеренный пик памяти.
Слишком большая задача отклоняется с `SCIENCE_MEMORY_BUDGET`.

## `RadiometerObservationEngine.generate(twin, seed=42)`

`twin` — `TwinRunResult` с расписанием и исполненными действиями.
Генератор использует общие маски наблюдений одиночного телескопа:
учитывает реально доступные интервалы, калибровки и потери данных.
Наблюдения выбираются из целей с `produces_observations=True`.
Метод `exposure_actions(schedule)` возвращает имена соответствующих
размещённых действий.

Для каждого действия и каждого диапазона получается пригодное множество
интервалов. Экспозиция — сумма их длин:

$$
t_{\mathrm{usable}}=\sum_k(t_{k,\mathrm{end}}-t_{k,\mathrm{start}}).
$$

При `partial_science_allowed=False` неполное наблюдение не становится
частичным измерением: ему требуется весь предусмотренный объём пригодной
экспозиции. При явном разрешении частичных данных шум считается по
сохранившемуся времени.

### Полученные прибором и доступные на Земле данные

`data_location='acquired'` использует пригодные интервалы полученной
экспозиции. Этот режим не доказывает, что данные доставлены на Землю.

`data_location='ground'` дополнительно пересекает их с интервалами,
для которых подтверждена доставка из накопителей L3. Учитываются
принадлежность данных действию и диапазону и распределение по группам
памяти. Доставка лишь одной части распределённого потока не даёт полного
наблюдения. Передача неизвестных исходных байтов буфера не подменяет
доставку данных конкретной экспозиции.

Если сведения о доставке отсутствуют, наблюдение исключается с причиной
`delivery_lineage_unavailable`. Если до конца прогноза получена лишь часть
данных, снова применяется правило `partial_science_allowed`. Режим `ground`
подтверждает доступность по окончании рассчитанного прогноза; он не включает
время последующей научной обработки.

### Независимый шум и общая погрешность

`noise={'type': 'independent', 'source_ref': ...}` означает отсутствие
добавочной коррелированной ошибки. Полная ковариация тогда состоит из
тепловых дисперсий.

Для `type='additive_covariance'` задаются `source_ref`, `unit`,
`observation_keys` и `covariance`. Каждый ключ — пара `action_id`, `band`.
Она обозначает **имя действия**, а не ID источника. Ключи уникальны;
матрица должна покрывать все пригодные измерения. Единица должна
переводиться в `Jy2`, матрица — быть положительно полуопределённой.

Функция `additive_covariance(noise, rows, config)` выбирает строки и
столбцы по `rows[*]['observation_id']` и `band`. При исключении наблюдений
берётся соответствующая подматрица. Итог генератора равен

$$
C=\operatorname{diag}(\sigma_{\mathrm{th},i}^2)+C_{\mathrm{add}}.
$$

Для общей аддитивной калибровочной ошибки стандартного отклонения s:

$$
C_{\mathrm{add}}=s^2\mathbf 1\mathbf 1^T,\qquad
\operatorname{Var}(\widehat S)=s^2+
 \left(\sum_i\sigma_{\mathrm{th},i}^{-2}\right)^{-1}.
$$

При большом числе повторов уменьшается только второе слагаемое.
Это модель **аддитивной** ошибки; мультипликативный дрейф усиления
не включается автоматически под тем же названием.

Следующий самостоятельный пример проверяет именно шумовую модель двух
заданных экспозиций. Он не запускает физическое исполнение:

<!-- example: runnable correlated_radiometer_floor -->
```python
from runpy import run_path
import numpy as np
from planner.plugins.parameters import ParameterRegistry
from planner.plugins.science.spacecraft.radiometer_model import (
    additive_covariance, receiver_values,
)
from planner.physics.instrumentation.radiometry import radiometer_sigma
from planner.physics.statistics.linear_gaussian import linear_gaussian_estimate

config = run_path('tutorials/spacecraft/15_radiometer_example.py')['make_configuration']('source')
registry = ParameterRegistry.from_dict(config['parameter_registry'])
receiver = receiver_values(registry, config['receivers']['GP3'])
rows = [{'observation_id': name, 'band': 'GP3'} for name in ('first', 'second')]
noise = {'type': 'additive_covariance', 'source_ref': 'shared-offset-example',
    'unit': 'Jy2', 'observation_keys': [
        {'action_id': row['observation_id'], 'band': row['band']} for row in rows],
    'covariance': [[4.0, 4.0], [4.0, 4.0]]}
covariance = additive_covariance(noise, rows, config)
thermal = [radiometer_sigma(**receiver, integration_s=t) for t in (4, 2)]
covariance += np.diag(np.square(thermal))
result = linear_gaussian_estimate([[1.0], [1.0]], [5.0, 5.0], covariance,
    parameter_scales=[1.0], rank_rtol=1e-12)
np.testing.assert_allclose(result['covariance'], [[4 + 1/6]])
print('Ошибка потока с общей калибровкой, Ян:', np.sqrt(result['covariance'][0][0]))
```

### Возвращаемый набор измерений

| Поле | Содержимое |
| --- | --- |
| `records` | Одна строка на пригодную пару действие–диапазон |
| `observation_id`, `goal_id`, `target_id`, `band` в записи | Связь с действием, целью, источником и приёмником |
| `exposure_s`, `usable_intervals_s` | Время, действительно использованное для шума |
| `thermal_sigma_jy` | Тепловая ошибка до добавочной ковариации |
| `flux_measurement_jy` | Одна реализация измеренного потока |
| `arrays['design']`, `measurements`, `covariance` | Матрица чувствительности, измерения в Ян, полная ковариация в Ян² |
| `arrays['parameter_names']`, `truth` | Пары источник–диапазон и синтетические истинные потоки |
| `arrays['excluded']`, `unknown_parameters` | Причины исключения и неизвестные входные величины |
| `provenance['data_location']`, `observation_assessment` | Выбранное место доступности и оценка пригодности наблюдений |

Случайные ошибки выбираются совместно из полной ковариации с заданным
`seed`. Для повторного опыта с другой реализацией меняйте `seed`, сохраняя
физические входы. Не редактируйте получившиеся измерения как будто они
принадлежали прежней реализации: их целостность проверяется при оценивании.

## `RadiometerScienceEngine.infer(dataset)`

Метод сверяет формат, научную конфигурацию, паспорт и неизменность записей,
после чего решает обобщённую задачу наименьших квадратов. Для полного ранга:

$$
F=A^TC^{-1}A,\qquad
\widehat x=F^{-1}A^TC^{-1}y,\qquad
\operatorname{Cov}(\widehat x)=F^{-1}.
$$

Реализация использует преобразование шума и разложение по сингулярным
значениям из [общего статистического модуля](../../physics/statistics/estimation.md).
Неявное априорное распределение не добавляется. Если хотя бы одна
объявленная пара не определима, оценка всего заявленного вектора остаётся
неопределимой; отсутствующие потоки не заполняются нулями.

`ScienceEvaluation.inference` содержит `estimate`, `covariance`, `fisher`,
`formal_sigma_jy`, `flux_errors_jy`, исходную `truth`, имена параметров,
ранг и диагностические величины. `parameter_units` — Ян, `covariance_unit`
— Ян², `fisher_unit` — обратные Ян².

| `metrics` | Значение |
| --- | --- |
| `observations`, `excluded_observations` | Число пригодных и исключённых записей |
| `identifiable`, `rank`, `dof` | Определимость, ранг и число степеней свободы |
| `worst_flux_sigma_jy` | Наибольшая формальная ошибка среди всех объявленных потоков |
| `minimum_expected_snr` | Минимальное отношение **истинного заданного** потока к его формальной ошибке |
| `flux_rmse_jy` | Среднеквадратичное отклонение оценок от истины по параметрам одной реализации |
| `chi_square`, `reduced_chi_square` | Квадратичная невязка и её приведённое значение, если знаменатель положителен |

`flux_rmse_jy` не является эмпирической ошибкой по ансамблю независимых
экспериментов. Для такой проверки нужно повторять генерацию шума и сравнить
распределение оценок с формальной ковариацией. При недостаточном ранге
точность, ожидаемое отношение сигнал/шум и ошибка восстановления имеют
значение `None`.

Ошибки настройки дают `RADIOMETER_CONFIG_INVALID` либо ошибку паспорта и
единиц. Изменённый набор или его конфигурация дают `SCIENCE_DATA_CHANGED`.
Физическая непригодность отдельных интервалов обычно отражается в
`excluded`; её нельзя смешивать с программной ошибкой чтения данных.

## Оценка полноты программы без физической чувствительности

Отдельные профили `single_dish` и `single_dish_completion` считают
доли выполненных целей и суммы явно заданных приоритетов. Они полезны
для планирования программы, но не вычисляют шум потока или информацию
Фишера. Их `predicted_snr` остаётся неизвестным. Для физической чувствительности
нужен описанный в этой главе радиометрический профиль и полный набор его
приборных входов.

Исходники: [генератор и оцениватель](../../../../src/planner/plugins/science/spacecraft/radiometer.py),
[конфигурация и ковариация](../../../../src/planner/plugins/science/spacecraft/radiometer_model.py),
[формат настроек](../../../../src/planner/plugins/science/spacecraft/schemas/single-dish-radiometry-1.0.json),
[маски и полнота наблюдений](../../../../src/planner/plugins/science/spacecraft/spacecraft.py).
