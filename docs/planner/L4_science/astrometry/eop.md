# Параметры вращения Земли по наземной РСДБ

РСДБ измеряет разность времён прихода волнового фронта к двум станциям. Положение базы зависит от вращения Земли. Задержка чувствительна к `xp_rad`, `yp_rad` и `ut1_s`. Оценивайте ПВЗ совместно с поправками часов и влажной атмосферы: они также меняют задержку.

Модуль работает с исполненными сканами наземной сети. Полная внешняя ARIADNA
вычисляет средние задержки и их производные по ПВЗ. Генератор добавляет
заданные случайные ошибки; отдельный решатель восстанавливает параметры по
задержкам с учётом полной ковариации. Орбита космического аппарата для этого
не нужна: обе станции находятся на Земле.

## Выбор режима и последовательность расчёта

У сценария `antennaarray` должны быть выбраны
`snapshot.profile.observation = 'eop'` и
`snapshot.profile.science = 'fisher'`. В `snapshot.config['science']`
задают `delay_model` с `engine='ariadna'`, шумы, масштабы параметров и
истинные смещения для синтетического опыта. Обычный пример планирования
антенной сети не включает этот научный режим автоматически.

Последовательность через [MissionPlanner](../../architecture/API.md):

1. `schedule(intent)` строит расписание, `check(plan)` проверяет его условия.
2. `simulate(plan, seed=...)` рассчитывает исполнение антеннами.
3. `synthesize(execution, seed=...)` создаёт `SyntheticDataset`.
4. `infer(dataset)` возвращает `ScienceEvaluation`.

Стадии 3 и 4 доступны также непосредственно как
`EopObservationEngine().generate(execution, seed=42)` и
`FisherScienceEngine().infer(dataset, retain_curve=True)`.
Так можно менять способ оценивания одного сохранённого набора измерений,
не повторяя физическое исполнение и полную модель задержек.

## Минимальный самостоятельный пример

Пример запускается из корня репозитория в окружении с планировщиком и полным
`asc-ariadna-runtime`. Требуется локальный файл JPL по указанному пути.
Если он расположен иначе, измените только этот путь. Каталоги EOP и нагрузок
берутся из установленного `ariadna_data`. Никакие файлы не скачиваются.

Функция [make_intent](../../../../tutorials/astrometry/02_eop_example.py) задаёт один
скан трёх станций. Координаты и скорости станций взяты из примера внешней
библиотеки. Механические ограничения, шумы и априорное распределение заданы
как учебные входы, а не как подтверждённый паспорт реальной сети.

<!-- example: runnable eop_separate_stages -->
```python
from runpy import run_path
from planner import MissionPlanner
from planner.domain import MissionProject

make_intent = run_path('tutorials/astrometry/02_eop_example.py')['make_intent']
intent = make_intent('build/aps/projects/model-inputs/models/ariadna/linux_p1550p2650.440t')
project = MissionProject(name='eop-one-scan')
project.add_item(intent)
planner = MissionPlanner(project)

plan = planner.check(planner.schedule(intent))
assert plan.status == 'FEASIBLE'
execution = planner.simulate(plan, seed=42)
assert execution.success
measurements = planner.synthesize(execution, seed=42)
estimate = planner.infer(measurements)

print('Измерений:', estimate.metrics['observations'])
print('Ранг данных:', estimate.metrics['data_rank'])
print('Ранг с априорными ограничениями:', estimate.metrics['posterior_rank'])
print('Ошибка UT1 с учётом prior, с:', estimate.metrics.get('sigma_ut1_s'))
assert len(measurements.records) == 3
assert not estimate.metrics['data_identifiable']
assert estimate.metrics['posterior_identifiable']
```

Этот пример показывает, как получить результат, и одновременно — как его
не переоценить. Три станции дают три базы, но их станционные разности связаны:

$$
\tau_{AC}=\tau_{AB}+\tau_{BC}.
$$

Для одного направления и одного момента
времени чувствительность содержит только два независимых сочетания
станционных величин. При десяти неизвестных конечная апостериорная ошибка
опирается на явно заданное априорное распределение. Она не доказывает, что
одного скана достаточно для определения ПВЗ.

## Программа нескольких сканов

Аргументы `--icrf3` и `--programme` открывают собственную программу с
табличными координатами. Пользователь задаёт источники, станции и длительность экспозиции; GDS и механика сети проверяют фактическую исполнимость. Пример ниже
записывает программу для эпохи открытого туториала. Для другого сеанса
укажите каталог и горизонт наблюдений.

<!-- example: fixture programme -->
```python
import json
from pathlib import Path

sources = [
    'ICRF J073019.1-114112',
    'ICRF J080248.0+180949',
    'ICRF J083155.0+084743',
    'ICRF J070001.5+170921',
    'ICRF J083740.2+245423',
    'ICRF J080512.8-011113',
    'ICRF J075052.0+123104',
    'ICRF J074640.4+273459',
]
programme = {
    'horizon_s': 1280,
    'scan_intents': [
        {'candidate_id': 'scan-' + letter, 'source_id': source,
         'duration_s': 25, 'optional': False,
         'station_ids': ['synthetic-0', 'synthetic-1', 'synthetic-2']}
        for letter, source in zip('abcdefgh', sources, strict=True)
    ],
}
Path('programme.json').write_text(json.dumps(programme, indent=2))
```

Загрузите официальную [таблицу ICRF3 S/X](https://datacenter.iers.org/products/reference-systems/celestial/icrf3/icrf3sx.txt).
В качестве JPL используйте локальную эфемериду, совместимую с ARIADNA. Команда
ниже создаёт проект, закрепляет входные файлы в CAS, выполняет пять операций и
записывает ссылки на входы в `network.inputs.json`, результаты — в
`network.stages.json`.

```sh
python tutorials/astrometry/02_eop_example.py --ephemeris /path/to/linux_p1550p2650.440t \
  --icrf3 icrf3sx.txt --programme programme.json --data-root build/eop-data \
  --output build/network.json --stages
```

Координаты берутся из выбранных строк ICRF3. Для короткой сессии L2/L3
используют координаты полюса и UT1–UTC в начале наблюдений, полученные
линейной интерполяцией соседних дат C04. L4 использует таблицу C04
и каталоги океанической и атмосферной нагрузки и сведения об антеннах. Ошибки измерений и характеристики
приводов задаются в открытом примере. Время научной готовности требует
отдельно заданной доставки и обработки данных.

## `EopObservationEngine.generate(execution, seed=42)`

Для очереди укажите пять ArtifactRef в `science.delay_model.file_refs`: `ephemeris`, `eop`, `VLBI_ocload_40.cat`, `VLBI_atmload4_12.cat` и `antenna-info.cat`. ProjectStore проекта проверяет размер и SHA-256 перед вызовом движка. Происхождение содержит хеши файлов и параметры вызовов ARIADNA. Для локального ввода доступны `ephemeris_path` и `eop_path`.

При расчёте производных ARIADNA читает отдельную копию EOP с заданными
смещениями. В описании вызова `eop_source` соответствует исходной таблице,
а `inputs['eop']` — данным конкретного расчёта. Хеши JPL и трёх сопутствующих
каталогов в квитанции должны совпасть с закреплёнными входами проекта.
При несовпадении расчёт отклоняется с `0273_DELAY_MODEL_INPUT_CHANGED`.

В установленной библиотеке `pin_files(store, project_id, ephemeris=…, eop=…)`
из `planner.plugins.science.astrometry.ariadna_inputs` закрепляет файлы
пользователя. Серверный Python-клиент загружает их через `upload_file`.
Функция `make_intent(file_refs=refs)` в открытом примере использует эти же
привязки. Ключ `--stages` примера сохраняет результаты отдельных операций
schedule, check, simulate, synthesize и infer.

`execution` — результат L3 с расписанием и списком `executed_actions`.
Метод выбирает выполненные `science_scan`, исключает сканы с зарегистрированным
отказом наблюдения и создаёт все пары участвующих в каждом скане станций.
Список соответствующих имён действий доступен через
`exposure_actions(schedule)`. Переходы, остановки и холостое время сами по
себе измерений задержки не дают.

Одна запись соответствует одной базе в середине скана:

$$
t_i=t_{\mathrm{start}}+\frac{T_{\mathrm{scan}}}{2},\qquad
 \tau_{ab}=\tau_b-\tau_a.
$$

Здесь `t_i` — секунды от `snapshot.epoch_utc`. Полином ARIADNA берётся внутри
его области определения. Генератор не интегрирует отдельные отсчёты задержки
по всей экспозиции и не уменьшает `delay_sigma_ps` автоматически при увеличении
длительности скана. Это входная ошибка **одного измерения**, в пикосекундах.
Длительность влияет на расписание и время измерения.

### Параметры обратной задачи

Порядок станций определяется списком `snapshot.config['stations']`.
Первая станция служит опорой для неизвестных смещения и дрейфа часов.
Для N станций число компонентов равно

$$
p=3N+1.
$$

Они расположены в следующем порядке:

| Порядок | Имя в `parameter_names` | Физический смысл и единица |
| --- | --- | --- |
| Первые три | `xp_rad`, `yp_rad`, `ut1_s` | Постоянные поправки к входным ПВЗ: рад, рад, с |
| Смещения для всех станций, кроме опорной | `clock_offset:<station_id>` | Смещение часов относительно опорной станции, с |
| Дрейфы всех станций, кроме опорной | `clock_drift:<station_id>` | Линейный дрейф часов, с/с |
| По одному на каждую станцию | `zwd:<station_id>` | Поправка влажной задержки в зените как длина пути, м |

`parameter_scales` содержит p строго положительных конечных масштабов
в тех же физических единицах. `true_parameter_offsets` содержит p
конечных истинных смещений. Сейчас ненулевыми могут быть только первые
три компонента: интерфейс генератора не задаёт произвольное истинное
смещение часов или ZWD в ARIADNA. Ненулевой компонент после третьего
вызывает `0279_DELAY_MODEL_PARAMETER_UNSUPPORTED`.

Нулевые истинные смещения часов и ZWD не означают отсутствие их случайных
ошибок или исключение из оцениваемых неизвестных. Стохастические часы и
атмосфера задаются отдельно, через ковариацию.

### Среднее и производные

Для каждого ПВЗ выполняется центральная разность полной модели:

$$
A_{ij}=\frac{\tau_i(\boldsymbol p_0+h_j\boldsymbol e_j)
                    -\tau_i(\boldsymbol p_0-h_j\boldsymbol e_j)}{2h_j}.
$$

Положительные шаги `derivative_steps.xp_rad`, `yp_rad`, `ut1_s` задаются явно.
На один набор сканов нужны номинальный расчёт и шесть возмущённых — семь
вызовов ARIADNA. Ненулевое истинное смещение ПВЗ требует ещё одного вызова.
Шаг производной не является ошибкой измерения. Его выбирают так, чтобы
численная разность была устойчивой при требуемой точности опыта.

Производные по станционным неизвестным имеют вид

$$
A_{i,b_k}=s_{ik},\quad A_{i,d_k}=s_{ik}t_i,\quad
 A_{i,z_k}=\frac{s_{ik}m_w(\varphi_k,e_{ik})}{c},
$$

где `s_ik` равен −1 для первой станции базы, +1 для второй и 0 для
неучаствующей; `m_w` — влажная функция отображения Niell. Модель и единицы
`m_w` разобраны в [главе об атмосфере](../../physics/astrometry/atmosphere.md).

В хранимой матрице применено масштабирование

$$
D=\operatorname{diag}(s_1,\ldots,s_p),\quad
 \boldsymbol z=D^{-1}\delta\boldsymbol p,\quad A_s=AD.
$$

`arrays['design']` — именно `A_s`, а `truth_scaled` — **z**.
Единица отклика остаётся секундой. Физические производные по первым трём
ПВЗ отдельно сохранены в `record['partials']`.

Измерение строится по полной модели, а не по той же линейной формуле,
которую затем обращает решатель:

$$
y_i=\tau_i(\boldsymbol p_{\mathrm{true}})-\tau_i(\boldsymbol p_0)
           +\varepsilon_i,\qquad \boldsymbol\varepsilon\sim\mathcal N(0,C).
$$

Ошибка линеаризации сохраняется как `linearization_remainder_s`:

$$
r_{\mathrm{lin}}=\mathbb E[y]-A_s\boldsymbol z_{\mathrm{true}}.
$$

Поэтому можно увидеть, когда
линеаризация уже даёт существенное смещение.

### Полная ковариация ошибок

Независимая ошибка измерения базы и станционные процессы складываются:

$$
C=\sigma_\tau^2 I+\sum_k S_k
       \left(C_{\mathrm{clock},k}+M_k C_{\mathrm{wet},k}M_k\right)S_k^T,
 \qquad \sigma_\tau=10^{-12}\,\texttt{delay\_sigma\_ps}.
$$

`S_k` вставляет знаки участия станции в строки измерений;
`M_k` переводит влажный путь в задержку, с диагональными элементами

$$
(M_k)_{ii}=m_w(\varphi_k,e_{ik})/c.
$$

Ковариация часов измеряется в с²,
влажного пути — в м². Часы и атмосфера каждой станции должны быть заданы
через `clock_noise` и `wet_turbulence`; их функции и параметры описаны
в [соответствующей главе](../../physics/astrometry/atmosphere.md).

Один станционный процесс влияет сразу на несколько баз и моментов времени.
Замена C её диагональю изменила бы задачу. Генератор сохраняет эти
корреляции, проверяет положительную определённость C и использует её
при выборке шума с указанным `seed`.

### Возвращаемый `SyntheticDataset`

| Поле | Содержимое |
| --- | --- |
| `records` | Строки измерений с `scan_id`, `source_id`, `station_a`, `station_b`, `time_s` и границами скана |
| `reference_delay_s` в записи | Номинальная задержка полной модели, с |
| `expected_delay_s`, `observed_delay_s` | Истинное среднее и реализация с шумом, с |
| `sigma_delay_s` | Корень из диагонали полной ковариации, с; не описание независимости строк |
| `arrays['design']`, `arrays['covariance']` | Матрица чувствительности: строки — измерения, столбцы — параметры; квадратная ковариация измерений, с² |
| `arrays['residual']` | Наблюдённая задержка минус номинальная, с; ещё не остаток после подгонки |
| `parameter_names`, `parameter_scales`, `truth_scaled` в `arrays` | Порядок, масштабы и истинные безразмерные параметры |
| `expected_residual_s`, `linearization_remainder_s` в `arrays` | Точное среднее разности и ошибка его линеаризации, с |
| `provenance['delay_model_calls']` | Входы и настройки всех вызовов внешней модели |

Если пригодных баз нет, возвращается пустой набор с `arrays['empty']=True`.
Нулевая точность из пустого набора не возникает. Полная плотная ковариация
требует памяти порядка квадрата числа измерений. До её выделения выполняется оценка бюджета;
`1151_SCIENCE_MEMORY_BUDGET` означает отказ начать слишком большой расчёт.
`retain_noise_components=False` сокращает сохраняемую детализацию отдельных
шумов, но не убирает корреляции из полной ковариации.

## `FisherScienceEngine.infer(data, retain_curve=True)`

Метод решает линейную задачу для сохранённых измерений. Он не вызывает
ARIADNA и не изменяет физическое исполнение. В `data` должны быть согласованы
записи, матрица чувствительности, положительно определённая ковариация,
масштабы и имена параметров. `retain_curve=False` позволяет не сохранять
кривые накопления информации при сериях повторных оценок; определение
показателей и порога точности остаётся тем же.

Решатель разлагает ковариацию и приводит шум к единичной матрице:

$$
C=LL^T,\qquad \widetilde A=L^{-1}A_s,\qquad
\widetilde y=L^{-1}y.
$$

При явно заданном
априорном среднем `z_0` и точности P:

$$
F_d=\widetilde A^T\widetilde A,\quad F=F_d+P,\qquad
 \widehat z=F^{-1}(\widetilde A^T\widetilde y+Pz_0).
$$

Формула записана для определимой задачи; реализация проверяет ранг через
сингулярные числа, а не безусловно обращает вырожденную матрицу. Параметры
`prior_covariance_scaled` или `prior_precision_scaled` задают априорные
ограничения в координатах z. Если при заданном prior не указан
`prior_mean_scaled`, используется нулевое среднее и это отмечается в
происхождении результата. Без явного prior регуляризация не добавляется.

Физическая оценка и ковариация:

$$
\widehat{\delta p}=D\widehat z,\qquad C_p=DF^{-1}D.
$$

Для ПВЗ берётся блок первых трёх строк и столбцов физической ковариации после совместного оценивания часов
и ZWD. `fisher_effective_scaled` — обратный к соответствующему блоку
ковариации **масштабированных** ПВЗ. Это эквивалентно исключению остальных
неизвестных через дополнение Шура, если нужные блоки обратимы.

### Как читать `ScienceEvaluation`

| Поле | Интерпретация |
| --- | --- |
| `metrics['data_rank']`, `data_identifiable` | Ранг и определимость всех объявленных неизвестных по данным |
| `posterior_rank`, `posterior_identifiable` | Те же свойства после добавления явного prior |
| `sigma_xp_rad`, `sigma_yp_rad`, `sigma_ut1_s` | Корни диагонали физической ковариации; при prior — апостериорные ошибки |
| `sampling_sigma_*` | Разброс оценки при повторении шума и фиксированных истине и prior |
| `error_*` | Оценка минус известная синтетическая истина для одной реализации |
| `inference['estimate']`, `covariance` | Полный физический вектор и его ковариация, включая часы и ZWD |
| `inference['residuals_s']` | Измеренные разности задержек минус отклик оценённой модели, с |
| `inference['expected_bias_given_truth']`, `expected_mse_given_truth` | Ожидаемое смещение и средняя квадратичная ошибка при известном среднем генератора |
| `provenance['prior_explicit']`, `applicability` | Наличие априорной информации и границы толкования результата |

При фиксированном prior ковариация повторных оценок равна

$$
D F^{-1}F_dF^{-1}D,
$$

а не `C_p`. Средняя квадратичная ошибка дополнительно
содержит квадрат смещения. Поэтому маленькая `sampling_sigma_*` сама по
себе не доказывает малую ошибку восстановления. Подробности решателя и
численных критериев ранга — в [статистическом API](../../physics/statistics/estimation.md).

Если задача не определима, `estimate` и `covariance` остаются `None`,
а конечные `sigma_*` не публикуются. При отсутствии наблюдений `observations=0`,
но доступная точность не превращается в ноль. `science_ready_time_s` равно
`None`: транспорт данных и обработка коррелятором в этом оценивателе
не рассчитаны. Время достижения информационного порога не заменяет время
готовности научного продукта.

## Убрать prior и увидеть недостаток данных

Следующий независимый пример повторяет короткий расчёт, затем меняет только
условия обратной задачи. Повторно запускать ARIADNA для удаления prior не нужно.

<!-- example: runnable eop_compare_explicit_prior -->
```python
from copy import deepcopy
from runpy import run_path
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.plugins.science.astrometry.antennaarray import FisherScienceEngine

intent = run_path('tutorials/astrometry/02_eop_example.py')['make_intent'](
    'build/aps/projects/model-inputs/models/ariadna/linux_p1550p2650.440t')
project = MissionProject(name='eop-prior-comparison')
project.add_item(intent)
planner = MissionPlanner(project)
execution = planner.simulate(planner.check(planner.schedule(intent)), seed=42)
data = planner.synthesize(execution, seed=42)
with_prior = FisherScienceEngine().infer(data)

without_prior_data = deepcopy(data)
without_prior_data.snapshot.config['science'].pop('prior_covariance_scaled')
without_prior = FisherScienceEngine().infer(without_prior_data)
assert with_prior.metrics['posterior_identifiable']
assert not without_prior.metrics['posterior_identifiable']
assert without_prior.inference['estimate'] is None
print('Число неизвестных:', len(data.arrays['parameter_names']))
print('Ранг без prior:', without_prior.metrics['data_rank'])
```

Для исследования точности нужны разные направления и моменты наблюдения,
физически обоснованные ошибки и серии независимых реализаций. Модель не
оценивает структуру источника и систематическую ошибку атмосферной модели.
Эти ограничения сохраняются даже при полном ранге матрицы.

Исходники: [генератор и оцениватель](../../../../src/planner/plugins/science/astrometry/antennaarray.py),
[подготовка входов ARIADNA](../../../../src/planner/plugins/science/astrometry/ariadna_eop.py).
Описание внешней библиотеки, файлов и знаков баз — в [ARIADNA API](../../external_modules/ARIADNA.md).
