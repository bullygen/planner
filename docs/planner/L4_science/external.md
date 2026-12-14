# Подключение внешних научных модулей (L4)

## Получить и обработать измерения

Функция `generate(execution, context)` выбирает фактические экспозиции из `TwinRunResult` и моделирует шум. Верните измерения с единицами через `context.dataset`. Укажите формат в `data_schema` и виды научных действий в `observation_kinds`.

Функция `infer(dataset, context)` оценивает параметры по сохранённому набору измерений и их ковариации. Верните оценку, неопределённость и условия применимости через `context.science`. Для неопределимого параметра верните `None`.

<!-- example: fixture spectrum_run -->
```python
observer_module.use(intent)
science_module.use(intent)
schedule = planner.schedule(intent)
execution = planner.simulate(schedule)
measurements = planner.synthesize(execution)
estimate = planner.infer(measurements)
```

Для отдельного прибора укажите `instrument_selection=True` и вызовите `synthesize_instrument`. Контекст передаст выбранную установку. [Выбор прибора](../L3_simulator/antenna/instruments.md)

[Объявление модуля и установка в worker](../architecture/EXTENSIONS.md)

## Задать режим и опорную экспозицию

В [примере двух приёмников](../../../tutorials/antenna/19_instruments.py) схема `OBSERVER` задаёт режимы. Оба прибора по умолчанию измеряют полный поток. В `world.py` создайте три наблюдения, затем задайте первому прибору разность с опорой.

<!-- example: fragment receiver -->
```python
world.receiver('receiver_a').configure(
    mode='difference',
    on=['common-exposure', 'exposure-00001'],
    reference='exposure-00002',
)
```

В Python вызовите `configure` у результата `world.mount`. Передайте имена или объекты из `world.observe`. Укажите все рабочие экспозиции и общую опору одного прибора. Остальные параметры сохранятся.

Модуль читает режим и имена из `context.parameters`. Генератор сверяет заявки с исполнением L3. Обработчик усредняет рабочие измерения с весами, обратными дисперсиям. Опору вычитает один раз, её дисперсию добавляет один раз. Разность `flux_difference` и её ошибка `flux_difference_sigma` выражены в Ян. Для постоянного источника ожидаемая разность равна нулю, отдельный отсчёт зависит от шума.

Свой режим добавьте в `parameters.properties.mode.enum` модуля L4 и реализуйте его обработку. Для режима с опорой объявите `on` и `reference`. Радиометр S02 принимает `configure(mode='spectrum', on=..., reference=...)` и прежний вызов `spectrum`.

## Измерить и восстановить спектр в SciPy

[Учебный пакет](../../../tutorials/antenna/16_external_spectrum.py) подключает обе части L4 через Python API без нового типа сценария или команды. SciPy генерирует гауссов шум и решает нелинейную обратную задачу. Выбор хранится в `EngineProfile`, измерения в `SyntheticDataset`, оценка в `ScienceEvaluation`.

## Что моделируется

Один идеальный калиброванный приёмник измеряет полную мощность постоянного источника в нескольких диапазонах. Сетевой скан L3 подтверждает участие выбранной станции. Остальные станции участвуют только в расчёте движения. Сигналы не складываются, интерферометрические видности не вычисляются.

В ограниченной полосе действует степенной закон.

$$
S(\nu)=S_0\left(\frac{\nu}{\nu_0}\right)^{\alpha}.
$$

Опорная частота задана в Hz, плотность потока в Jy. При отрицательном безразмерном индексе поток убывает с частотой. Модель исключает поглощение, изменение усиления, структуру и собственный шум яркого источника, ошибки калибровки и время смены приёмника.

RMS шума даёт функция [`radiometer_sigma`](../../../src/planner/physics/instrumentation/radiometry.py).

$$
\sigma_i=\frac{\mathrm{SEFD}}
{\eta\sqrt{n_{\mathrm{pol}}\,\Delta\nu\,t_i}},\qquad
y_i=S(\nu_i)+\epsilon_i,\qquad
\epsilon_i\sim\mathcal{N}(0,\sigma_i^2).
$$

SEFD задаёт шум системы в единицах потока. Полоса измеряется в Hz, фактическая экспозиция — в секундах. Поляризации независимы и равночувствительны. Эффективность между нулём и единицей. Нулевая линия известна и вычтена без отдельного наблюдения вне источника.

[`scipy.stats.norm`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.norm.html) создаёт выборку по общему `seed` и идентификатору наблюдения. Исключение скана сохраняет шум остальных измерений. Для повтора нужны те же входы и версии библиотек из описания результата.

Учебный источник имеет поток 2 Jy на 2 GHz и индекс −0.7. На 1, 2 и 4 GHz экспозиции длятся по 25 секунд. Для всех частот заданы SEFD 500 Jy, полоса 1 MHz, две поляризации и эффективность 0.9. Характеристики синтетические.

## Обратная задача и смысл ковариации

Обработчику нужны измеренные потоки, частоты и RMS ошибок. Истинные значения генератора не требуются. Логарифм амплитуды обеспечивает положительный поток.

$$
a=\ln\!\left(\frac{S_0}{1\,\mathrm{Jy}}\right),\qquad
x_i=\ln\!\left(\frac{\nu_i}{\nu_0}\right),\qquad
m_i=(1\,\mathrm{Jy})\exp(a+\alpha x_i).
$$

[`scipy.optimize.least_squares`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.least_squares.html) минимизирует сумму квадратов нормированных невязок с `loss='linear'` и заданным якобианом.

$$
r_i=\frac{m_i-y_i}{\sigma_i},\qquad
\chi^2=\sum_i r_i^2,\qquad
J_{i,:}=\frac{m_i}{\sigma_i}\begin{pmatrix}1&x_i\end{pmatrix}.
$$

Дисперсии известны и не зависят от невязок. При полном ранге и сходимости внутри области поиска сингулярное разложение якобиана даёт локальную ковариацию.

$$
C_{a,\alpha}=(J^{\mathsf T}J)^{-1},\qquad
C_{S_0,\alpha}=T\,C_{a,\alpha}\,T^{\mathsf T},\qquad
T=\begin{pmatrix}S_0&0\\0&1\end{pmatrix}.
$$

`flux_sigma_jy` и `index_sigma` — корни диагональных элементов последней матрицы. Эти локальные неопределённости не дают эмпирическую ошибку серии, доверительные интервалы произвольной формы или подтверждение характеристик прибора. Относительный порог ранга равен `1e-10`. Априорные ограничения и добавки к диагонали для устранения вырожденности не применяются.

Логарифм амплитуды ограничен от −20 до 20, индекс от −10 до 10. При активной границе или отсутствии сходимости оценка и ковариация равны `None`. Локальная сходимость не гарантирует глобальный минимум. Отношение частоты к опорной допустимо от 0.1 до 10. Пределы — 64 измерения и 100 вычислений невязок.

## Как пример использует общую связку

`generate` выбирает исполненные интервалы, применяет радиометрическую формулу и вызывает `norm.rvs`. Верните результат через контекст.

<!-- example: fixture generate -->
```python
return context.dataset(records=rows, arrays=arrays, fidelity='synthetic_radiometer',
                       provenance={'demonstration': True, 'hardware_certified': False})
```

Ядро добавляет снимок задачи, идентификатор расписания, `seed`, описание модуля и контрольную сумму измерений. Для `context.exposure_actions()` объявите `observation_kinds=('science_scan',)` один раз.

Вызовите обратную задачу в `infer`.

<!-- example: fixture infer -->
```python
result = fit_spectrum(dataset.records, dataset.arrays['reference_hz'],
    control=context.check, max_nfev=context.parameters['max_nfev'])
return context.science(metrics=metrics, units=units, inference=result,
                       fidelity='synthetic_radiometer')
```

Задайте физические показатели `metrics` и единицы `units`. Контекст заполнит служебные поля `ScienceEvaluation`. Объявите общую `DATA_SCHEMA` для `observer_module` и `science_module`. Опубликуйте оба через `plugin(...)`. В Python их возвращают `SpectrumObservation()` и `SpectrumScience()`. Предел вычислений невязок из `parameters` доступен по HTTPS без отдельного обработчика.

## Два подключаемых исполнителя и общий контракт

<!-- example: fixture spectrum -->
```python
observer.generate(execution, seed=42)  # Из TwinRunResult получаем SyntheticDataset
science.infer(dataset)                # По SyntheticDataset получаем ScienceEvaluation
observer.exposure_actions(schedule)   # ID научных действий для экспозиции
```

| Исполнитель | Регистрация | Выбор в snapshot |
| --- | --- | --- |
| `SpectrumObservation` | `kind='observation'`, ID `example-spectrum-observation` | `profile.observation` |
| `SpectrumScience` | `kind='science'`, ID `example-spectrum-fit` | `profile.science` |

У обоих исполнителей есть `spec: EngineSpec`. Поле `data_schema` в `spec.capabilities` описывает формат `SyntheticDataset` на выходе генератора и входе обработчика. APS проверяет его до сохранения и перед оценкой. Форматы без декларации по-прежнему проверяет сам движок.

Реестр проверяет методы и сигнатуры L4. `run_science` передаёт копию и отклоняет изменения входа, неверный тип результата, чужое расписание или физический снимок и неконечные числа. Для числовых метрик, включая вложенные сводки, укажите единицы Astropy. Сохраните `None` и строковые статусы неизвестности. Не приписывайте единицу величине неизвестной размерности. Такой результат нельзя использовать как численный критерий L1.

Проверка охватывает публичные операции, серии, учебные исполнения и анализ нескольких каналов. В `provenance.l4_call` остаются движок, метод, идентификатор входа и `seed`. Они позволяют сверить данные. Научную корректность внешней библиотеки проверяйте отдельно.

В `bind_run_control(control)` передайте объект с методом `check()`. Генератор проверяет остановку между сканами, обработчик — при расчёте невязок. Без worker действует общий порт бюджета. После прерывания повторите расчёт сохранённого входа с тем же `seed`. Состояние SciPy не сохраняется.

## Физические входы и формат измерений

Задайте входы в `scenario.config['external_spectrum']`.

| Поле | Значение |
| --- | --- |
| `station_id`, `target_id` | Одна участвующая станция и один наблюдаемый источник |
| `reference_hz` | Положительная опорная частота в Hz |
| `true_flux_jy`, `true_index` | Истинные параметры синтетического источника. `None` означает неизвестный вход |
| `sefd_jy`, `bandwidth_hz`, `efficiency` | SEFD в Jy, полоса в Hz, безразмерная эффективность. Неизвестные допускают `None` |
| `polarizations` | Одна или две независимые поляризации. Укажите `None`, если число неизвестно |

Для каждой цели задайте `parameters['frequency_hz']`. Генератор сверяет идентификатор действия, цель, вид, параметры и ресурсы с планом. Подтверждённый интервал должен лежать внутри планового. При сокращении используется фактическая длительность. Пропущенные сканы попадают в `arrays.excluded`. Даже при `execution.success=False` подтверждённые действия могут дать частичные данные.

| Поле записи | Смысл |
| --- | --- |
| `observation_id`, `goal_id` | Связь измерения с действием и исходной целью |
| `station_id`, `target_id` | Приёмник и источник. Смешивать их в одной оценке нельзя |
| `start_s`, `exposure_s` | Начало и подтверждённая длительность, секунды исходной эпохи |
| `frequency_hz` | Центральная частота, Hz |
| `flux_jy`, `sigma_jy` | Измеренный поток и известный RMS, Jy |

`arrays` хранит `schema_version`, единицы, `reference_hz` и причины исключений. В `fit_spectrum` передайте только записи и опорную частоту. `measurement_hash` связывает измерения, единицы и эту частоту. После правки записи создайте новый набор.

Генератор исключает измерения неизвестного источника или приёмника с причиной `unknown_source_or_receiver`. При `observations=0` параметры и неопределённости равны `None`. На одной частоте оба параметра совместно не определяются (`RANK_DEFICIENT`). Шумовые отсчёты сохраняют отрицательные значения.

## Отдельный Python-пакет

Скопируйте учебный файл в `src/scipy_spectrum_example/__init__.py`. Рядом с `src` создайте `pyproject.toml`.

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "example-scipy-spectrum"
version = "0.1.0"
dependencies = ["asc-mission-planner>=0.1.1,<0.2", "scipy>=1.16,<2", "numpy"]

[project.entry-points."planner.plugins"]
scipy_spectrum = "scipy_spectrum_example:application_plugin"

[tool.setuptools.packages.find]
where = ["src"]
```

Установите пакет в среду приложения и worker. Дочерний процесс найдёт обоих исполнителей через точку входа. Для блокнота доступна ручная регистрация в `example_planner`. Пользователь задаёт программу операций без изменений SciPy.

## Полный расчёт с явно включённой наукой

<!-- example: runnable external_spectrum_evaluate -->
```python
from scipy_spectrum_example import example_planner

planner, intent = example_planner(science=True)
result = planner.evaluate(intent)
assert result.feasible and result.twin.success
assert result.science.inference['identifiable']
assert result.science.metrics['observations'] == 3
assert result.science.metric_units['reference_flux_jy'] == 'Jy'
print(result.science.metrics)
```

Критерий L1 — формальная неопределённость индекса с единицей `1`. Если она неизвестна, `evaluation_status` вернёт `1155_SCIENCE_OBJECTIVE_UNAVAILABLE`. В `example_planner()` и `example_intent()` укажите `science=True`, в командной строке — `--science`. По умолчанию оценивается только расписание.

## Раздельная генерация и обработка

<!-- example: runnable external_spectrum_separate -->
```python
from scipy_spectrum_example import example_planner

planner, intent = example_planner(science=True)
schedule = planner.schedule(intent)
execution = planner.simulate(schedule)
data = planner.synthesize(execution, seed=7)
repeated = planner.synthesize(execution, seed=7)
assert data.records == repeated.records
science = planner.infer(data)
assert science.inference['rank'] == 2
assert science.inference['dof'] == 1
assert science.metrics['index_sigma'] > 0
print(data.records[0], science.inference['covariance'])
```

Для сравнения обработчиков сохраните измерения. Выберите совместимый формат и единицы. Укажите идентификатор обработчика в профиле производного набора или через [научные каналы](README.md). Повторное исполнение не требуется.

## Отсутствие данных и недостаток частот

Следующий блок проверяет только обратную задачу на явно заданных записях.
Он не имитирует отчёт цифрового двойника и не подтверждает исполнение антенны.

<!-- example: runnable external_spectrum_rank -->
```python
from scipy_spectrum_example import fit_spectrum

empty = fit_spectrum([], reference_hz=2e9)
assert empty['status'] == 'NO_DATA' and empty['estimate'] is None
rows = [{'frequency_hz': 2e9, 'flux_jy': value, 'sigma_jy': 0.1}
        for value in (1.9, 2.0, 2.1)]
unresolved = fit_spectrum(rows, reference_hz=2e9)
assert unresolved['status'] == 'RANK_DEFICIENT'
assert unresolved['estimate'] is None and unresolved['covariance'] is None
```

В `fit_spectrum(records, reference_hz, *, control=None, max_nfev=100)` параметр `control` принимает функцию проверки остановки. Исполнитель получает объект через `bind_run_control` и передаёт численной функции свой метод `check_control`.

## Запуск установленного пакета отдельным worker

<!-- example: runnable external_spectrum_worker -->
```python
from tempfile import TemporaryDirectory
from scipy_spectrum_example import WORKFLOW, example_intent
from aps_app.jobs.scenario_runner import run
from planner.storage.local_project_store import ProjectStore

with TemporaryDirectory() as directory:
    receipt = run(WORKFLOW, data_root=directory, project_id='spectrum-example',
        source=example_intent(science=True), attributes={'compute_budget': {
            'cpu_count': 1, 'rss_bytes': 1024**3, 'wall_time_s': 30.0,
            'cpu_time_s': 30.0, 'simulator_calls': 20}})
    assert receipt['status'] == 'COMPLETE'
    project = ProjectStore(directory).open('spectrum-example')
    result = project.get_item(receipt['results']['result']['output']['name'])
    assert result.feasible and result.science.metrics['observations'] == 3
    print(result.objectives)
```

## Отказы и точки входа API

| Код или статус | Значение |
| --- | --- |
| `1144_SCIENCE_CONTRACT_INVALID` | Не объявлен нужный метод или неверна схема данных |
| `1146_SCIENCE_DATA_INVALID` | Формат не соответствует выбранному обработчику |
| `0767_OBSERVATION_RESULT_MISMATCH` | Генератор вернул данные другого физического контекста или расписания |
| `1149_SCIENCE_INPUT_CHANGED` | Внешний модуль изменил переданную копию входа. Проект не сохраняет такой результат |
| `1167_SCIENCE_UNIT_MISSING` | Числовая метрика не объявила единицу |
| `1145_SCIENCE_DATA_CHANGED` | Изменились измерения, их единицы или опорная частота |
| `NO_DATA`, `RANK_DEFICIENT` | Нет данных или два параметра нельзя определить совместно |
| `NOT_CONVERGED`, `BOUNDARY` | Нет допустимого внутреннего решения в области численного примера |

См. [методы и проверка вызова](../../../src/planner/runtime/engines/science.py),
[контроль результатов](../../../src/planner/domain/simulation/science.py),
[типы L4](../../../src/planner/ports/engines.py).
Предметные функции `generate`, `infer`, `fit_spectrum`, `example_intent`
и `example_planner` находятся во внешнем учебном пакете.

[Все уровни внешних модулей](../architecture/EXTENSIONS.md),
[Примеры Python](../TUTORIALS.md).
