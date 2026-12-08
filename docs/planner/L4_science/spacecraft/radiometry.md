# Радиометрия одиночного телескопа

Погрешность плотности потока зависит от пригодной экспозиции, чувствительности приёмника, полосы, числа независимых поляризаций и модели ошибок. Более длинная экспозиция уменьшает тепловую ошибку. Общая калибровочная погрешность может сохраняться при повторных наблюдениях.

`RadiometerObservationEngine` моделирует измерения по исполнению L3. `RadiometerScienceEngine` оценивает постоянный поток каждой пары «источник — диапазон» с полной ковариацией. Приоритет цели в чувствительность не входит.

## Модель сигнала и её границы

Широкополосная модель предполагает постоянный неполяризованный точечный источник, вычтенный известный фон и фиксированный системный шум. Она не оценивает фон, спектральный наклон, переменность и нелинейность усиления.

Для независимых измерений одного потока

$$
y_i=S+\varepsilon_i,\qquad
\sigma_{\mathrm{th},i}=\frac{\mathrm{SEFD}}
 {\eta\sqrt{n_{\mathrm{pol}}B\,t_i}}.
$$

Поток и SEFD выражены в Ян, полоса B — в Гц. Время `t_i` — пригодная экспозиция в секундах. Укажите рабочую SEFD: диаметр зеркала и диапазон её не определяют.

В векторе потоков каждой паре «источник — диапазон» соответствует отдельный столбец. Строка измерения имеет единицу в этом столбце:

$$
y=A x+\varepsilon,\qquad
 A_{ij}=\begin{cases}1,&\text{измерение }i\text{ относится к паре }j,\\
                     0,&\text{иначе},\end{cases}
\qquad \operatorname{Cov}(\varepsilon)=C.
$$

Потоки одного источника в разных диапазонах независимы в модели. Время и мощность аппарата берутся из L3.

## Спектральная линия

В `line_spectrum` задайте границы каналов в Гц в системе приёмника, матрицу отклика и источник линии. Уровень континуума относится к середине окна, наклон выражен в Ян за его полную ширину. Гауссова линия усредняется по каналу. Шум зависит от ширины канала и пригодной экспозиции L3.

Упорядочите вектор по экспозиции, затем по частоте. Для матриц вычитания ON/OFF `D` и смешивания каналов `M` получаем

$$
A=D\otimes M,\qquad C_{\mathrm{out}}=A C_{\mathrm{raw}} A^T .
$$

Повторное использование OFF связывает экспозиции, а пересекающиеся строки
отклика связывают частоты. В туториале сглаживание Ханнинга использует веса
¼, ½, ¼ и отбрасывает два края. [Описание сглаживания CASA](https://casa.nrao.edu/active/docs/doxygen/html/namespacetask__hanningsmooth.html).

`infer` оценивает амплитуду линии в Ян, центр и стандартное отклонение в Гц, уровень и наклон континуума для каждого направления или разности ON/OFF. `formal_sigma` и `covariance` описывают локальную линеаризацию. Повторные каналы учитываются по рангу ковариации. При нехватке данных, вырожденности, остановке оптимизатора или решении на границе возвращаются причина и пустая оценка. Вероятность обнаружения и полноту обзора оценивайте по отдельному ансамблю с критерием отбора.

## Подключение и самостоятельный сквозной пример

Для `spacecraft` задайте `profile.observation='radiometer_observation'` и `profile.science='radiometer_gls'`. Входы укажите в `scenario.config['science']['radiometer']`.

[Пример](../../../../tutorials/spacecraft/15_radiometer_example.py) использует динамику SOAP и учебный приёмник. Экспозиция 4 с, SEFD 1000 Ян, полоса 1 МГц, одна поляризация, эффективность 1, поток 5 Ян. Параметры цифровой записи задаются отдельно от радиополосы.

Запустите пример из корня репозитория. Нужны `SoapAdapter`, собранный SOAP runtime и его данные. Движение рассчитано симулятором. Приборные параметры синтетические.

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

При одном измерении и одном параметре оценка совпадает с измерением: невязка равна нулю, формальная ошибка — 0,5 Ян. При нуле степеней свободы `reduced_chi_square` не определено.

## Один опорный скан для нескольких измерений

Задайте ON и OFF обычными целями с разными `target_id`, потоками в `sources` и пригодными записями общей полосы. В `science.radiometer.on_off_pairs` свяжите цели по именам.

```json
[
  {"on_goal": "on-1", "off_goal": "reference", "band": "GP3"},
  {"on_goal": "on-2", "off_goal": "reference", "band": "GP3"}
]
```

Общая опора использует одно измерение OFF в обеих разностях. Для `data_location="ground"` доставка обязательна также для OFF. При непригодной опоре зависимые пары попадают в `excluded`. Для нескольких экспозиций OFF в одной полосе задайте разные имена целей.

В строке матрицы вычитания коэффициент ON равен +1, коэффициент его OFF равен −1. Для исходных измерений и их совместной ковариации

$$
y=Mx,\qquad C_y=MCM^T.
$$

При независимом шуме исходных измерений ковариация разностей с общим OFF равна дисперсии OFF. `arrays.raw_observations` хранит измерения и ковариацию в Ян². У каждой разности указаны оба действия и пригодные интервалы. К разности потоков в Ян прибавьте независимо известный поток опоры, чтобы получить абсолютный поток.

Запустите туториал с `--on-off --stages`. Две ON и общий OFF длятся по 4 с. Для потоков 5 и 2 Ян и независимого теплового шума объединённая формальная ошибка разности составляет около 0,612 Ян.

## `configuration(scenario)` — научные настройки

`radiometer_model` возвращает `(config, registry)` — копию настроек и проверенный `ParameterRegistry`. Проверки используют JSON-схему из `schema()` и физические единицы записей.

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

Эта строка обозначает перечисленные допущения. Изменение строки не меняет физику.

В `receivers[band]` укажите ключи `sefd`, `bandwidth`, `polarizations`, `efficiency` записей прибора. `receiver_values(registry, definition)` возвращает `sefd_jy`, `bandwidth_hz`, `polarizations` и `efficiency`. Допустимы 1 или 2 поляризации. Расчёт шума проверяет положительность SEFD и полосы и допустимость эффективности.

Строка `sources` задаёт `target_id`, `band` и `flux_parameter`. Порядок строк задаёт порядок параметров. Укажите объявленный приёмник и неотрицательный поток в Ян. При неизвестном потоке или характеристике измерение не создаётся.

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

Проверка входов не запускает SOAP. Перед выделением плотных массивов `require_memory` сравнивает оценку объёма с меньшим из лимитов задачи и 256 МиБ. Превышение даёт `1151_SCIENCE_MEMORY_BUDGET`. Пиковое потребление измеряется отдельно.

## `RadiometerObservationEngine.generate(twin, seed=42)`

В `twin` передайте `TwinRunResult` с расписанием и исполнением. Генератор применяет маски одиночного телескопа с учётом калибровок, допустимых интервалов и потерь. `exposure_actions(schedule)` возвращает действия целей с `produces_observations=True`.

Для пары «действие — диапазон» пригодная экспозиция равна сумме длин интервалов:

$$
t_{\mathrm{usable}}=\sum_k(t_{k,\mathrm{end}}-t_{k,\mathrm{start}}).
$$

При `partial_science_allowed=False` требуется полная экспозиция. Если частичные данные разрешены, расчёт шума использует сохранившееся время.

### Полученные прибором и доступные на Земле данные

`data_location='acquired'` учитывает полученную экспозицию независимо от доставки.

`data_location='ground'` оставляет интервалы с подтверждённой доставкой из L3 по действию, диапазону и группам памяти. Части распределённой записи или исходные байты неизвестного происхождения не подтверждают полную экспозицию.

Без сведений о доставке наблюдение получает причину `delivery_lineage_unavailable`. Для частично доставленных данных действует `partial_science_allowed`. Состояние `ground` проверяется на конец прогноза без времени последующей обработки.

### Независимый шум и общая погрешность

При `noise={'type': 'independent', 'source_ref': ...}` ковариацию образуют только тепловые дисперсии.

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

При повторении измерений уменьшается только второе слагаемое. Модель описывает аддитивную ошибку, мультипликативный дрейф усиления задаётся отдельно.

Пример проверяет шум двух экспозиций без запуска L3.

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

Один `seed` задаёт совместную реализацию шума из полной ковариации. Для новой реализации измените `seed` и сохраните физические входы. Изменение готовых измерений нарушит проверку целостности.

## `RadiometerScienceEngine.infer(dataset)`

Перед обобщённым МНК метод проверяет формат, научную конфигурацию, параметры прибора и целостность записей. При полном ранге

$$
F=A^TC^{-1}A,\qquad
\widehat x=F^{-1}A^TC^{-1}y,\qquad
\operatorname{Cov}(\widehat x)=F^{-1}.
$$

[Статистический модуль](../../physics/statistics/estimation.md) преобразует шум и использует сингулярное разложение. Априорное распределение не добавляется. Если данные не определяют хотя бы один поток, оценка всего вектора неопределима.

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

Для эмпирической ошибки повторите независимые реализации шума и сравните распределение оценок с формальной ковариацией. Одного `flux_rmse_jy` недостаточно. При неполном ранге точность, ожидаемое отношение сигнал/шум и ошибка восстановления равны `None`.

Ошибка настройки даёт `0961_RADIOMETER_CONFIG_INVALID` либо ошибку параметров или единиц. После изменения набора или конфигурации возникает `1145_SCIENCE_DATA_CHANGED`. Физически непригодные интервалы обычно перечислены в `excluded`.

## Оценка полноты программы без физической чувствительности

Профили `single_dish` и `single_dish_completion` считают долю выполненных целей и сумму их приоритетов. `predicted_snr` остаётся неизвестным. Для шума потока и информации Фишера используйте радиометрический профиль и его приборные входы.

Исходники: [генератор и оцениватель](../../../../src/planner/plugins/science/spacecraft/radiometer.py),
[конфигурация и ковариация](../../../../src/planner/plugins/science/spacecraft/radiometer_model.py),
[формат настроек](../../../../src/planner/plugins/science/spacecraft/schemas/single-dish-radiometry-1.0.json),
[маски и полнота наблюдений](../../../../src/planner/plugins/science/spacecraft/spacecraft.py).
