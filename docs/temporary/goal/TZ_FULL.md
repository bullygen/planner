# Полное ТЗ для разработки, научного моделирования и UX/UI

> Действующее уточнение владельца: текущая работа должна прежде всего
> обеспечить проходимость workflow и pipeline, в том числе многократных
> запусков через научный блок. Разработка научного содержания и его приёмка
> отложены до отдельного ТЗ. Сейчас разрешены обозначенные заглушки L4
> и номинальная связка API ARIADNA без физических расчётов. Численные научные
> требования этого документа сохраняются как последующий этап и не требуют
> сейчас изобретать физическую модель. Архитектура, сценарии, формы,
> сохранение, повторение и сравнение результатов остаются в текущей работе.

---

# ЧАСТЬ 1: техническое задание и план разработки

# Скорректированное техническое задание и план разработки

**Версия ТЗ:** 2026-10-26; **статус:** задание на доработку существующего проекта, не акт приёмки кода.
**Назначение:** входной документ для ИИ-агента Codex, разработчиков, руководителя исследования и научных соавторов.
**Сопутствующие документы этого комплекта:** `02_PHYSICS_AND_SCIENCE_SPEC.md`, `03_UX_UI_SPEC.md`, `04_CODEX_EXECUTION_PROMPT.md`.

## 0. Главная цель и её отличие от предыдущего приоритета

Разработай в существующем репозитории модульную исследовательскую систему, позволяющую выполнять **все восемь** групп воспроизводимых вычислительных экспериментов для заявленных публикаций:

1. КРСДБ «Спектр-М»: оптимизация сеанса по ожидаемому качеству восстановления изображений сверхмассивных чёрных дыр и других заданных радиоисточников.
2. Single Dish «Спектр-М»: многокритериальное расписание наблюдений с временными окнами, расходованием и разгрузкой момента, теплом, энергией, памятью и связью.
3. Наземная сеть РСДБ: оптимизация расписания для оценивания параметров вращения Земли (ПВЗ/EOP), в том числе при отказах и ограничении времени публикации результата.
4. «Арка-М»: мониторинг Солнца, событийная полнота, непрерывность и своевременность получения данных; отдельно — основной аппарат и отделяемый автономный измерительный модуль.
5. Группировки: организация наблюдений и передачи научных данных с ресурсными балансами на каждом КА, ограничениями наземных станций и задержками данных.
6. Transformer: обучение нейросетевого планировщика на данных симуляции, оценка пригодности, обобщения и экономии вычислений.
7. Fine-tuning открытой decision model: адаптация доступной архитектуры к временным и ресурсным ограничениям, сравнение с предыдущими подходами.
8. Inverse design: параметрическая оптимизация формы/оптических свойств солнечного экрана с целью уменьшения момента от солнечного давления в заданной научной программе, с геометрическими и тепловыми ограничениями.

**Все направления входят в поддерживаемые сценарии приложения; ни одно не вычеркивать из архитектуры.** Но качество публикации нельзя гарантировать исключительно выполнением ПО. Каждой статье необходимы самостоятельная гипотеза, сравнение с опубликованными методами, независимые проверки, исследование неопределённости и действительные количественные результаты. Реализованные сценарии без такого evidence не помечать как «готовая статья».

Приоритет разработчика меняется с инфраструктурной полноты на **исполняемые end-to-end эксперименты и научную оценку**. Этим решением отменяется прежний *приоритетный* запрет на развитие научных моделей, записанный в `docs/temporary/goal/CURRENT.md` на 12 октября 2026 года; **локальные ограничения памяти и запрет тяжёлых запусков на рабочей машине сохраняются**. Не менять прочие утверждённые владельцем семантики без необходимости и документированного основания.

### 0.1. Временные рамки и критерии успеха

- Начало: 26 октября 2026 года. До **26 декабря 2026** все восемь направлений должны иметь хотя бы воспроизводимый, физически и математически честный исследовательский маршрут; основная цель — содержательные численные результаты и готовые графики всех публикаций. Если отдельное исследование не проходит научную проверку, сохранить его как отрицательный/частичный результат, а не подделывать готовность.
- До **26 января 2027** — обеспечить экспорт данных, рисунков и таблиц, достаточных для подготовки и отправки рукописей. Написание статьи и редакционное принятие не являются гарантированными свойствами программного кода.
- Параллельность работ разрешена после стабилизации общих контрактов. Начинать все восемь сценариев отдельно, копируя движок и модели, запрещено.

## 1. Обязательный старт: установить реальное состояние репозитория

**Выполни до любой модификации кода.** В самом репозитории сначала прочитай:

- `docs/temporary/goal/CURRENT.md`, `docs/temporary/goal/CURRENT.md`, `docs/temporary/goal/CURRENT.md`;
- `docs/architecture/README.md`, `PLUGINS.md`, `DATA_CONTRACTS.md`, `WEB_EXTENSIONS.md`;
- `docs/external_modules/SOAP.md` и Python API адаптера;
- `docs/physics/` и `docs/architecture/DATA.md`;
- `docs/L1`–`docs/L4`, `docs/training` и `docs/experiment`;
- `docs/deployment/{SERVER,COMPUTE_BUDGETS,DEPENDENCIES}.md`, текущие скрипты `deploy/`;
- все доступные `docs/sources/requirements/vision_*.md` и документы `docs/sources/`, если их байты действительно присутствуют в checkout.

Создай `docs/temporary/goal/CURRENT.md`: для каждого требуемого вычисления укажи реальные module/import path, entrypoint, вход/выход, тип фактической проверки, источник чисел, тест и статус `existing_verified / existing_unverified / partial / missing`. **Не переписывай уже реализованные части из-за несовпадения их имён с этим ТЗ.** Проверяй код и assertions — наличие документа/теста не является подтверждением научной работоспособности.

Снимок `docs/temporary/goal/CURRENT.md`: 146 сверенных разделов (107 проверенных в своей области, 39 частично); программные пробелы как минимум в КА §§32–33, КРСДБ §§1–2, 16, 19, 24–26, обучении §§2, 7, 13, 16, 19, 26, 29, 32, 37, 46–47, 49. Это исходный audit backlog, а не механическое требование заново переписать 21 раздел. Подтверди актуальность по текущему checkout.

### 1.1. Сохраняемые архитектурные границы

| Каталог | Назначение и допустимые изменения |
|---|---|
| `src/mission_planner/domain/` | Только общие, сериализуемые контракты; никакого знания об «Арке-М», «Спектре-М», SOAP или антеннах. |
| `operations/`, `app/`, `ports/` | Существующие MSB операции, очередь, разрешения, durable artifacts и контракты исполнителей; расширять лишь общими примитивами. |
| `plugins/outer/` (L1) | Многокритериальный поиск, Парето, робастность, чувствительность, multi-fidelity и inverse-design codec. |
| `plugins/scheduler/` (L2) | GDS/repair, временные окна, переходы, компиляция процедур, проверка hard-ограничений, блоковые/условные решения. |
| `plugins/twin/` (L3) | SOAP adapter, механика, модель ресурсов КА, события, отказы, натурные ограничения; наземная сеть со своим twin. |
| `plugins/science/` (L4) | Модели измерений, научные inverse problems, Fisher/GLS, imaging, EOP, солнечная информативность. |
| `plugins/training/` | Данные учителя, GPU-обучение, моделирование episodes, checkpoint, модели и допуск. |
| `plugins/experiment/` | Общие протоколы, матрицы запусков, сравнение и публикационные результаты. |
| `physics/` | Сценарно независимые физические законы и проверенные утилиты с единицами. |
| `scenarios/` | Композиции действий/моделей/настроек для BMSS Navigator, SVLBI, EOP, solar monitor, fleet, inverse design. |
| `adapters/web/`, `ui/` | Транспорт и UI оболочка, представления и формы через существующую декларацию плагинов. |

Уточнение владельца от 5 ноября: внутри уровней `plugins`, а также `physics` и
`scenarios`, предметный код разделён на домены `spacecraft`, `antenna`,
`astrometry` и другие содержательные категории. Многодоменные композиции
остаются на родительском уровне. Тесты, tutorials и `external` следуют тем же
границам; SOAP и SoapAdapter находятся рядом в `external/spacecraft`.

`msb_arch==3.1.2` — закреплённая в снимке версия. Если текущий checkout содержит другую утверждённую версию — зарегистрируй её, не понижай автоматически. Общие действия запускаются через `run_task` / `ScenarioTask`, без новых специальных MSB операций и маршрутов HTTP для каждой статьи. Существующие registered `worker` и `trainer` сохраняются. Для нового прибора не править центральный `if scenario == ...`.

### 1.2. Описание достоверности, обязательное во всех слоях

Используй в существующих manifest/provenance (или расширь обратно совместимым способом) следующие различения:

- `source_kind`: `flight_confirmed`, `project_published`, `heritage`, `literature`, `synthetic`, `user_assumption`, `unknown`;
- `model_fidelity`: геометрия / ресурсный баланс / агрегированная динамика / SOAP native / обоснованная научная модель;
- `calibration_status`, `coverage`, `model_assumptions`, `parameter_bounds`, `source_url_or_ref`, `retrieval_date`;
- `validity_scope`: structural / model_feasible / SOAP_dynamic / science_evaluated / hardware_certified (последнее **никогда** не выдавать без независимого инженерного подтверждения);
- результаты: `VALID`, `INVALID`, `UNKNOWN`, `NOT_AVAILABLE` в смысле фактически существующих enum; не нарушать их оригинальную семантику.

Не преобразовывать `UNKNOWN` в `0`, «порог не нарушен» или `VALID`. Точки заполнения по умолчанию, основанные на синтетических данных, должны иметь явную маркировку демонстрационного режима. Каждый входной параметр — единица, физический смысл, источник, допустимые значения, уровень подтверждения и (если есть) диапазон.

## 2. Единый исследовательский вычислительный контур

Исследовательский сценарий должен выражаться одной и той же связью сущностей:

`ExperimentDefinition → ParameterSet → ScenarioTask → L1 candidates → L2 structurally checked schedules → L3 forecast/ SOAP native → L4 scientific evaluation → Metrics/Uncertainty → RunManifest → Figures/Tables/Export`.

Каждая статья объявляет `ExperimentProtocol` (как plugin-level состав, без нового предметного MSB superclass) со следующими полями:

1. `hypothesis`, `experiment_family`, `scenario_id`, `scientific_goal`, `baseline_methods`;
2. snapshot входов, catalogue/orbit/ground network и `parameter_registry`;
3. переменные решения, связанные ограничения и допустимые алгоритмы;
4. матрица сценариев неопределённости (seeds, families, failure strata, интервалы параметров);
5. обязательные метрики с направлениями (`min/max`), единицами, скопом;
6. уровни точности и пороги запуска дорогого SOAP/L4;
7. правила разделения train/validation/test и hidden benchmarks;
8. время вычисления, RSS/VRAM, CPU affinity, количество вызовов SOAP, правила pause/resume;
9. обязательные агрегаты (baseline pairings, CI, ablations, plots, failure cases), пути артефактов;
10. контрольный hash протокола (изменение гипотезы/метрики после результатов создаёт новую версию).

Содержимое определения — данные, а не Python-код произвольного исполнения из браузера. Сценарные классы могут интерпретировать его через зарегистрированные безопасные обработчики.

### 2.1. Сравнение алгоритмов

Для каждой статьи организуй воспроизводимую сравнительную матрицу:

- `random_feasible/greedy` как нижняя ориентировочная baseline;
- классические CSP/GDS, существующие NSGA-II/GDE3, а при сопоставимой постановке CP-SAT или другой сильный решатель;
- предложенная модификация (иерархия, multi-fidelity, robustness и/или обученная модель);
- контрольные варианты без отдельных ограничений, без эвристики, без модельного уточнения;
- одинаковые входы, одинаковые семейства случайных возмущений и фиксированные измеренные вычислительные бюджеты.

Масштабируемость исследуется по числу действий, времени горизонта, количеству ресурсов и размерности научной обратной задачи. Указывай распределение качества, а не только лучший запуск. Выделяй режимы, где научная метрика неидентифицируема или ненадёжна.

### 2.2. Раздельная проверка корректности

Независимый `ScheduleChecker` должен пересчитывать из финального списка действий:
- интервалы и перекрытия, конфликты приборов/антенн, порядок и дедлайны;
- длительности `slew/dump/stabilization/calibration` и недопустимые разрывы;
- энергию, накопители, уникальные данные downlink, тепловые пределы;
- результаты native SOAP и полноту временного покрытия (проверка по фактической telemetry);
- научную пригодность лишь исполненных и доступных данных.

Нельзя считать «оба решателя согласны» независимым доказательством, если они используют один и тот же ошибочный evaluator. Для каждого баланса должны быть также малые аналитические тесты из `02_PHYSICS_AND_SCIENCE_SPEC.md`.

### 2.3. Многоточечная оптимизация с разной точностью (multi-fidelity)

Реализуй общие операции: `cheap_estimate`, `constraint_check`, `expensive_evaluate`, `update_surrogate_or_bound`, `retain_diverse_candidates`, `recheck_full_plan`. Дешёвая модель **не может** подписывать результат как SOAP-valid. Храни различие предсказанной метрики и подтверждённой; оцени долю ошибочного отсечения качественных расписаний и цену дорогих вызовов. Массовые кандидаты — только аналитическая/агрегированная модель; отобранные кандидаты — SOAP native; окончательные выводы — только после заданного L4 и независимого отчёта.

Кэш должен включать полный hash модели (включая исходные `Files/libs`, binary/adapter source), состояние prefix, выбранную ориентацию, единицы и epoch, action decisions, внешние модели, параметры, зерно стохастики и fidelity. При изменении upstream SOAP stale cache не выдаётся за текущую проверку.

## 3. Модель БМСС «Навигатор» и её варианты

**Обязательна параметризованная конфигурация**, а не универсальные предустановленные численные характеристики всех аппаратов. Раздели:
- `navigator_generic` — heritage / published family;
- `navigator_sm_project` — проектная модификация для «Спектра-М»;
- `navigator_arka_project` — отдельная проектная конфигурация «Арки-М»;
- `navigator_spectr_r_reference` и `navigator_spectr_rg_reference` — наследие, если требуется сравнение/регрессия;
- `synthetic_navigator_family` — заранее определённое пространство параметров для научных тестов.

Опубликуй паспорт параметров с указанием конфликтующих источников и **не усредняй** несопоставимые значения. Прямо в паспорт включи:

| Параметр | Опубликованное значение | Статус/ограничение |
|---|---|---|
| Масса общего «Навигатора» | 850–980 кг | Страница НПО Лавочкина; диапазон семейства, не значение «Навигатора-СМ». |
| Максимальная электрическая мощность для полезной нагрузки общего «Навигатора» | 600–1150 Вт | Не считать суммарной мощностью энергосистемы КА. |
| Масса проектного «Навигатора-СМ» | 1770 кг | Сайт «Миллиметрона»; конфигурация конкретного КА может отличаться. |
| Максимальная масса топлива «Навигатора-СМ» | 900 кг | Значение проектной конфигурации, не масса, действительно заправленная на орбите. |
| Канал «Спектра-М» в публикации проекта | до 1,2 Гбит/с | Не смешивать с достижениями НИОКР канала до 15 Гбит/с; проверить, что фактически относится к миссии. |
| Два модельных БРТК | по 600 Мбит/с | `docs/L3_simulator/spacecraft/simulator.md`, проектные параметры; unique throughput зависит от independent/duplicate. |
| Площадь СБ heritage | 8,17 м² | Сценарный heritage, не подтверждённые СБ «Спектра-М» или «Арки-М». |
| КПД СБ BOL heritage | 0,268 | Heritage/demo, не факт лётной конфигурации. |
| Деградация КПД heritage | 0,30 | Допущение, не универсальное старение. |
| Battery capacity upper bound demo | 70 Ah | Локальный контракт ресурсов, не проектное значение для каждой модификации. |
| SSD: 7 × 52,8 TB | 369,6 TB всего | Проектный сценарий «Спектра-М», не авторизованный production паспорт. |

Эта таблица задаёт ориентиры для **явных** исходных пресетов с источниками; при отсутствии подтверждения пользователю показывать `предположение/не подтверждено`.

**Источники:** `https://www.laspace.ru/ru/activities/products/platformy/bmss-navigadtor/`, `https://millimetron.ru/osnovnye-parametry/kosmicheskaya-platforma`, `https://onznews.wdcb.ru/oct26/sovet-ran-po-kosmosu-perspektivy-proektov-spektr-m-i-arka-m.html`, текущие `RESOURCES.md`, даты проверены 2026-10-26.

### 3.1. Динамика и SOAP

SOAP *Spacecraft Orbit and Attitude Prediction tool* — единственный по умолчанию native источник орбитальной и ориентационной динамики КА; upstream `https://github.com/afraerman/soap_development`, проверенная точка в текущей документации: `v0.2.0`, commit `<служебный идентификатор>` (на конкретном сервере заново проверь lock). **Не подменять** его численной интеграцией собственного двигателя. Не путать с NASA Satellite Orbit Analysis Program с похожей аббревиатурой.

Использовать фактически существующий API:

```python
from mission_planner.ports.simulator import SimulatorRequest
from soap_adapter import SoapAdapter, SoapSimulator
adapter = SoapAdapter(SoapSimulator(auto_update=False))
adapter.ensure_ready()
result = adapter.run(SimulatorRequest(
    simulator="soap", operation="propagate", payload=full_verified_payload,
    options={"timeout_seconds": 120.0},
))
```

`full_verified_payload` — **не заглушка**: получить действительную структуру из `docs/external_modules/SOAP.md`, существующих fixture и кода. Поддерживаемые публичные операции snapshot: `validate` и `propagate`; action compilation `stop`, `scan`, `slew`, `dump`. `checkpoint_restore=false`, `stateful=false`; для перехода из произвольного состояния — воспроизведение prefix, а не выдуманная native snapshot API. Не выдумывать `SOAP.run_thrm` или несуществующие hooks. SOAP используется только через Python API SoapAdapter. Подготовка и проверка native реализации принадлежат адаптеру; код планировщика не изменяет и не запускает C++ самостоятельно.

L3 должен возвращать состояние (позиция/скорость, quaternion wxyz, angular velocity, per-wheel momentum, fuel/impulses), фактически исполненные действия, trace, `SimulationIssue`, непрерывность горизонта, snapshot окружения, `SOAP build ID`, URL/file hashes, архив native input/output и время расчёта.

### 3.2. Сопряжение SOAP с ресурсными моделями

Сохраняй и проверяй уже реализованное:
- `twin/spacecraft/spacecraft_resources.py`, `twin/spacecraft/spacecraft_thermal.py`, downlink bookkeeping;
- солнечные панели с принятой политикой **постоянного оптимального наведения на Солнце без затенения** — не заменять её случайной ориентацией;
- АКБ/нагрузка, thermal one-node, температура, SSD-пулы/группы, две радиолинии и FIFO;
- режимы форматтера, энергетические цены новых действий, отказы, отключение функций при отказе;
- сопряжение причинного будущего после изменения решения и после failure event.

Использовать выведенные формулы `02_PHYSICS_AND_SCIENCE_SPEC.md`; не вводить фиктивные тепловые и мощностные зависимости. Вычисления ресурсов могут быть быстрыми, но валидность динамики SOAP устанавливается только native-движком. Проверить согласование времён/границ интервальных событий, единиц и отрицательных запасов. В модели тепла нельзя заменить `T^4` произвольным линейным затуханием без объявленного приближения.

### 3.3. Точность и неопределённость

Реализовать общую типизированную замену конфигурации параметров (already partly in `physics/statistics/estimation.md`). Для неизвестных реальных вероятностей отказов поддерживать **детерминированные failure strata и интервальные uncertainty sets**; не придумывать PMF. Для известной вероятностной модели — Monte Carlo с полными единицами covariance и фиксированными seed. При переключении параметров пересчитывать допуски, начальное состояние и весь зависимый prefix. Добавить критически важный отчёт о **переходах предпочтения расписаний** при изменении параметров (ranking reversals) и `value_of_information` в строго объявленной модели, без автоматической интерпретации «поможет реальному проекту».

## 4. Общие программные работы (один модуль / один физический или исследовательский вид деятельности)

### W00 — Инвентаризация, контрольные мини-прогоны и поддержка текущего ABI

**До:** часть путей есть по документации, но полной научной/серверной валидации нет.
**Сделать:** реестр действующих сценариев, `capabilities`, версии, валидирующие входы; собрать малую полноцепочечную задачу по каждому семейству без скрытых симуляторов. Исправить только обнаруженные контрактные ошибки.
**Приёмка:** `docs/temporary/goal/CURRENT.md`, список подтверждённых команд и доказательств; каждый demo output marked `synthetic`.

### W01 — Паспорт конфигурации КА/измерений/ресурсов

**Место:** общие contrаcts в `domain/` лишь при необходимости; предметные validators — `plugins/twin/` и `scenarios/`.
**Сделать:** versioned typed `ParameterRegistry` / validated source records для БМСС, устройств, приёмников, групп SSD, ограничений, стабильности наземных станций; JSON schema с единицами/provenance/bounds, пакет проверенных presets. Миграция существующих сценариев без потери данных.
**Приёмка:** неверные единицы и противоречащие паспорта отклоняются; неизвестные значения не нулевые; нет смешения generic/SM/Arka.

### W02 — L2↔L3 SOAP transition API и воспроизводимый дорогой oracle

**Место:** `plugins/scheduler/`, `plugins/twin/spacecraft/soap_adapter/`.
**Сделать:** полный публичный JSON переходов `start_state`, `end_state`, `start_epoch`, `prefix_ref`, `requested_duration`, `realized_duration`, `measurement_source`, `margin`, `issues`, `binary_hash`; поддержать кэш с правильной инвалидизацией; для всех допустимых кандидатов реальное probe и финальный full rollout. Не придумывать native resume.
**Приёмка:** набор тестов для изменившегося quaternion/epoch/asset hash; нарушение полученной длительности приводит к repair; SOAP failure не становится «success».

### W03 — Общий ресурсный ledger, энергия + тепло + SSD + downlink

**Место:** `plugins/twin/` + `physics/`.
**Сделать:** использовать текущие реализации и вынести общий *протокол подключения* ресурсных ограничений; не создавать единый навязанный resource_core для наземной сети. Энергия, тепло, память, каналы связи, ресурс научного инструмента проверяются совместно. Отдельные ресурсы не должны получать разные решения о той же временной границе.
**Приёмка:** conservation tests, power and temperature violations, unknown-model behavior, data duplication/unique delivery, FIFO, long sessions without large in-RAM array.

### W04 — Полная параметризация L1 и научные критерии

**Место:** `plugins/outer/` и плагины каждой научной задачи.
**Сделать:** замкнуть пробелы от `goal/CURRENT.md`: публичные decision JSON по срокам/количеству сканов, source order, antenna subset, band groups, calibration interval, downlink and dump policy, shape vector; использовать численные L4 метрики без подмены приоритетами. Интеграция GDE3/NSGA/сильных baselines.
**Приёмка:** JSON roundtrip, all decisions materially change plan or explicit `INACTIVE` reason, Pareto provenance, infeasible vectors accounted.

### W05 — Scientific L4 evaluators как взаимозаменяемые измерительные каналы

**Место:** `plugins/science/` + `physics/`.
**Сделать:** независимые измерительные models `geodetic_vlbi`, `interferometry`, `single_dish`, `solar_events`, `data_freshness`. Все работают **только по выполненным и доставленным при необходимости данным**. Реализовать common `MetricDefinition`, `ScientificDataset`, `EstimatorResult` / rank/dof/errors.
**Приёмка:** аналитические examples, explicit failures rank deficiency/coherence/calibration/data missing. Нет общей выдуманной метрики «scientific_value» без физической постановки.

### W06 — Робастность, отказоустойчивость, перепланирование

**Место:** `plugins/outer/`, `plugins/twin/` и `scenarios` adapters.
**Сделать:** deterministic fault strata, declared parameter uncertainty, post-failure feasible schedules, repair and recovery time, sensitivity, Pareto front sensitivity, paired random numbers; downtime of antenna != loss of drive, as currently stipulated.
**Приёмка:** сохранена изменённая начальная state, журнал причин и невыполненных целей; probability only with justified priors.

### W07 — Экспериментальные протоколы, re-runs, benchmark, publication exporter

**Место:** plugin-level protocol and `app` storage, presentation plugin.
**Сделать:** предварительная регистрация гипотез и метрик, immutable configurations, group repeats and CI, held-out tests, парные сравнения, budget-aware benchmarking; экспорт `.csv`/`.parquet`/`.json`, таблиц `.tex`, графиков `.svg`/`.pdf`/`.png` только из реально выполненных runs, рядом код plotting. Не пересчитывать результаты при открытии/скачивании.
**Приёмка:** clean environment reproduction of a tiny sample; data lineage source→artifact→plot; invalid run cannot be silently included among successful.

### W08 — Training producer и GPU learner

**Место:** `plugins/training/`, существующие job queues.
**Сделать:** поправить неполные teacher labels L1 и динамические L2 masks, instantiate episodes with actual state and consequences, make controlled mixed-fidelity training datasets. Train conditional transformer for next valid action/warm start and optional whole plan; train/validation/test splits by mission family & held-out parameter regimes. GPU training 1 A100, CUDA within existing Podman only after hardware validation.
**Приёмка:** measured wall time, peak VRAM, sample efficiency, final L2/L3 validity, new L4 scientific scores; OOD fallback to GDS baseline.

### W09 — Open decision model adaptation

**Место:** `plugins/training/` as alternative learner/head and `plugins/outer/` consumer.
**Сделать:** reproducibly implement/port `Decision Transformer` style (return-conditioned states/actions) from confirmed public implementation, compare scratch, pretrained (if actual compatible checkpoint and license available), fine-tuned; do **not** claim generic text LLM weights automatically transfer to continuous scheduling actions. Use licensed public checkpoints only and document exact source/checksum. Compare with ReSched concepts without asserting ReSched is validated on spacecraft.
**Приёмка:** dataset shape, explicit model origin, held-out gains, legality + repair, runtime, generalization; negative results retained.

### W10 — Parametric spacecraft geometry / SRP inverse design

**Место:** `physics/` geometry+SRP, `plugins/outer/` design codec, `plugins/twin/spacecraft/soap_adapter` polygon payload compiler, `scenarios/` shape experiment.
**Сделать:** versioned mesh parameterization (panels, folds, holes subject to constraints); compute polygon pressure and torque, collision/occultation/material/geometric feasibility; produce SOAP polygons/VTK in its real accepted format and measure moments from native SOAP over schedules. Optimization should consider several distinct observation plans and unknown albedo/optical coefficients rather than overfit one schedule.
**Приёмка:** physically correct plate tests, same-shape identity, orientation flip/shadowing rule, material admissibility, science/thermal constraints, SOAP roundtrip and Pareto; result labelled concept-level, **not certified flight design**.

### W11 — UX/UI, ресурсные управления и результаты

**Место:** reuse existing `ui/`, `adapters/web/` and plugin view schemas.
**Сделать:** весь предметный UX из `03_UX_UI_SPEC.md` без дублирования backend, без переноса десятков solver settings на главный экран.
**Приёмка:** browser end-to-end flows; clear unknown/actual vs predicted, no P0/P1 blockers, keyboard/zoom, safe pause/resume; minimal normal user journey.

### W12 — Реальное развёртывание и измерение на целевом сервере

**Место:** existing `deploy/` and resource manager.
**Сделать:** verify actual Podman, cgroup v2, CPU affinity/quota, RAM, GPU CDI and CUDA, SOAP native assets, IERS/SPICE inputs, pinned source builds and package; run only on server real benchmark jobs.
**Приёмка:** one end-to-end SOAP result, one geodetic result, one scientific SVLBI small result and one short GPU training run in **real** server with retained artifacts; pause/resume/orphan cleanup, no effect on other container/monitoring.

## 5. Публикационные сценарии: интеграция общих модулей

Общий `ExperimentProtocol` — это не восьмой вариант скопированного `planner.py`. Каждый сценарий собирает плагины и предоставляет физически определённые задачи.

| ID | Сценарий | L1 decisions | L2 hard | L3 | L4 и результат | Базовые сравнения |
|---|---|---|---|---|---|---|
| P1 | Space–ground imaging | start/duration, source, station subset, bands, calibration cadence | одновременность, видимость, наведение, windows | SOAP, SSD/power/thermal, ground antenna twin | uv, beam, visibilities, image inverse problem, held-out image error | uv heuristic, greedy windows, NSGA/GDE3 |
| P2 | Single Dish «Спектр-М» | target selection/order, roll, dump policies, downlink windows | visibility, manoeuvres, science continuity, resources | SOAP native + ledger | radiometer/instrument-specific science utility and throughput | time-fill, momentum reducer, NSGA/GDE3 |
| P3 | Geodetic EOP | source ordering, station subset, scans, buffers | antenna horizon, acceleration, station failure | antenna twin + outage/recovery | delay simulation, full Fisher (nuisance), GLS, empirical RMSE of xp/yp/UT1 | greedy, sked-like heuristics, uniform sky, robust optimized |
| P4 | «Арка-М» | cadence by instrument, event-resilient buffer, downlink, autonomous unit | observations cadence, independent data paths, energy/thermal | Navigator-class SOAP + two functional assets | event coverage, detectable loss, scientific latency/AoI | fixed cadence, data-first, adaptive |
| P5 | Satellite fleet data return | task allocation, contact windows, routes, priorities, retransmission/duplication | station time, power, thermal, SSD, link capacity | N independent spacecraft state ledgers + ground station twin | unique delivered science, deadline success, AoI, lost volumes | greedy earliest-deadline, contact fill, robust optimized |
| P6 | Transformer | warm start/action order, masked proposal | final L2 mandatory | teacher/evaluation L3 | L4 improvement at fixed budget, OOD | greedy/GDS/NSGA, simple MLP |
| P7 | Fine-tuned decision model | conditional actions/return target, reference selection | final L2 mandatory | same held-out L3 | valid cost/science/test shift | from-scratch, frozen reference model, classical |
| P8 | Screen inverse design | geometry/material params + representative observation set | manufacturability, limits/obscuration, asset integration | native SOAP SRP/attitude, thermal | momentum/fuel and science trade-offs across programs | flat baseline, symmetric shape, random shape, evolutionary |

**P4 distinction from October 2026 news:** основная обсерватория «Арка-М» предположительно передаёт данные раз в сутки на РТ-22 (Пущино); автономный отделяемый ОАИМ должен передавать данные круглосуточно с целевой задержкой в пределах 5 минут. Это **два разных объекта данных и связи**, не одна настройка канала. По опубликованной концепции основной аппарат строится на «Навигаторе» и находится у L1. Источник: пресс-служба РАН, 21.10.2026 `https://onznews.wdcb.ru/oct26/sovet-ran-po-kosmosu-perspektivy-proektov-spektr-m-i-arka-m.html`.

### 5.1. Исследовательская новизна и противодействие circular validation

- P1: оптимизация по image error на *невидимых при оптимизации* изображениях и проверка sensitivity к структурным и шумовым моделям.
- P2: влияние модельной неопределённости тепла/электричества/момента на Парето-фронт и ranking reversals; задача новой комбинации условий, а не повтор статьи JWST.
- P3: оптимизация информационной матрицы, подтверждённая независимой процедурой оценивания при атмосферных и часовых помехах.
- P4: режимы данных/частота observations и latency относительно каталогов событий и приемлемой модели обнаружения, а не эвристический «процент времени».
- P5: баланс уникальных доставленных данных с раздельной полезной нагрузкой, хранением, энергией и общей сетью; не имитировать реальные bitstream.
- P6/P7: новый класс наблюдательных ограничений, переносимость по аппаратным параметрам и научная эффективность при фиксированном бюджете. Различие экспериментальных вопросов P6/P7 должно быть доказано, иначе публиковать объединённо.
- P8: физически обоснованный параметрический SRP и устойчивость геометрического оптимума к выбору расписания/оптических параметров; не утверждать production shape.

## 6. Сервер: Podman, 256 CPU, 1 × NVIDIA A100 40 GB

Работа должна продолжить **имеющийся профиль существующего Ubuntu-контейнера с `tmux`**: `bash deploy/container-install.sh`, `bash deploy/container-start.sh` из исходного дерева, если после ревизии он всё ещё является утверждённым. Не создавать nested Podman и не менять чужие service/port mappings. Веб, worker и trainer уже существуют; развивай их, не создавая третью параллельную очередь вне MSB.

### 6.1. Правила ресурсов

- `256 CPU` — характеристика физического сервера, **не подтверждение**, что процесс видит все ядра; получать `sched_getaffinity`, cgroup quota, NUMA topology, реальные wall/RSS metrics. Планировщик не должен резервировать 256 CPU без лимита; выбрать configurable pool и сохранять часть под ОС/web/IO/DB. Бюджеты по нескольким заданиям координировать, не считать их просто разрешениями, допускающими переподписку CPU/RAM.
- `1 A100 40GB`: обучение и часть L4 image computations могут использовать CUDA; native SOAP и многие sparse CSP операции остаются CPU без фактического GPU бенефита. Подтвердить `nvidia-smi`, CUDA-PyTorch availability и фактически доступную VRAM **из контейнера**. A100 40GB не означает, что 40 GB доступны приложению при MIG или других GPU jobs.
- CDI для Podman предоставляется на стороне хоста `nvidia-ctk cdi generate`; запуск контейнера с GPU может использовать `--device nvidia.com/gpu=all` или именованный GPU. Из **внутри** существующего контейнера нельзя исправить host device mapping без административных действий. Не устанавливать драйвер на рабочую машину/внутрь приложения как обход этого ограничения.
- Встроить admission `gpu_count/gpu_vram_bytes`, `cpu_count`, `rss_bytes`, `soap_calls`, `wall_time`, `disk_bytes`; одну GPU training job выполнять за раз по умолчанию, вторые jobs — только по доказанным квотам/реальным VRAM limits; CPU-стадии параллелить только после измерения throughput vs interference.
- Дорогие L3/L4 datasets писать по частям в CAS/artifacts; потоковое чтение; операции stop/cancel/timeout над всем subprocess tree; resumes immutable snapshot; `OOM_GPU` — управляемая ошибка или снижение допустимого batch size с записью изменения конфигурации.
- CPU multithreading: явно управлять BLAS/OMP/MKL потоками внутри job; предотвращать размножение 256 потоков каждым из 256 workers. Логи actual CPU seconds, native SOAP count и CUDA memory peak.
- Apache Arrow/Parquet, NumPy mmap/chunking использовать только если уже есть или дают измеряемую пользу; не менять формат артефактов массово без миграции.

### 6.2. Безопасность

Снимок `goal/CURRENT.md` разрешает на выбранном профиле режим доступа без пароля; это **не** техническое доказательство его безопасной публичной экспозиции. Не отключать существующие Host/Origin/CSRF/path checks и не вводить `auth=none` как глобальное значение по умолчанию. Если веб публикуется за пределами доверенной сети, отдельный security review доступа/VPN/reverse proxy обязателен до внешнего научного запуска. Не менять сознательное решение владельца об auth mode без согласования, но явно зарегистрировать сетевой риск.

### 6.3. Проверяемые выходы сервера

`resource_receipt.json`: hostname/fingerprint без секретов, kernel, container id, cgroup v2 CPU/RAM, visible CPUs, accelerator/VRAM/MIG, CUDA & PyTorch, git and binary SHA, SOAP assets checksums, limits, sampled peak RAM/VRAM. Новые численные результаты без такого receipt допускаются как локальные/демо, но не как production benchmark.

## 7. Граф исполнения задач по зависимостям

Используй следующий DAG. Несколько агентов допускаются, только если не переписывают общий контракт одновременно.

```
W00 Audit/source evidence → W01 parameter passports → W02 SOAP boundary ─┐
                         └──────────→ W03 resource ledger ────────────────┤
W00 → W04 outer/L2 decisions ───────────────────────────────────────────────┤
W00 → W05 science estimators ───────────────────────────────────────────────┤
W00 → W07 protocol/benchmark/export ────────────────────────────────────────┤
                                                                         ├─→ P1/P2/P3/P4/P5 validated runs
W03 + W02 + W04 → W06 robust uncertainty ───────────────────────────────────┘
P1/P2/P3/P4/P5 results + W07 → W08 training → P6 → W09 model adaptation → P7
W02 + W03 + W04 → W10 solar design → P8
W00 + W07 → W11 UX/UI (incremental, not blocker of CLI science)
W00 + W02 + W03 → W12 server certification → all expensive production runs
```

Нельзя объявить P6/P7 готовыми до создания верифицированных baseline/curricula and evaluation, иначе модель учится по необоснованным меткам. P8 требует хотя бы ограниченного native SOAP surface-model path.

### 7.1. Календарь (контрольные результаты, не обещание научного успеха)

| Интервал | Поставка и измеримое доказательство |
|---|---|
| 26.10–01.11 | W00 реестр; источник BMSS/SOAP/audit; простые L2/L3/L4 fixtures и диссертационные hypothesis protocols всех 8. |
| 02.11–08.11 | W01–W03: паспорт/ресурсные балансы/SOAP boundary; реальные короткие серверные smoke; чистая baseline P3/P2/P1. |
| 09.11–22.11 | W04–W07: научные оценивающие блоки, first meaningful P3/P2/P1; P4 и P5 end-to-end на проектных данных; все метрики/ошибки сохраняются. |
| 23.11–06.12 | Исследования P1–P5, uncertainty; W08 GPU тренировка на небольшом, но корректно разделённом датасете; W10 primitive SRP surface tests. |
| 07.12–20.12 | Полные исследовательские группы, P6/P7 и P8 эксперименты, comparisons, failure modes, CI; UI smoke; export tables. |
| 21.12–26.12 | Научная/техническая заморозка, reproducibility receipts всех реально работающих scenarios, список не подтверждённых гипотез. |
| 27.12–26.01 | Воспроизведение при замечаниях, фиксация окончательных данных/графиков и поддержка подготовки/отправки статей без больших функциональных переписок. |

**Risk gate:** восемь *публикуемых* статей с независимой новизной за 2–3 месяца — высокий исследовательский риск. Не экономить время фиктивными физическими параметрами или подменой доказательств mock tests. Статус `experiment_executable` отличен от `research_conclusion_supported` и `manuscript_ready`.

## 8. Общие критерии приёмки каждого work package

Для каждого W## агент публикует запись в `docs/temporary/goal/CURRENT.md`:

1. Контракт и научный смысл действия, решение «reused vs changed vs new».
2. Точные изменённые файлы и соблюдение границ MSB/плагинов.
3. Проверенный первичный источник уравнений и аппаратных чисел + `source_kind`.
4. Unit/integration/property/regression tests и измеренные результаты, где применимо.
5. Истинный server runtime receipt и resource budget для тяжёлых тестов.
6. `UNKNOWN/INVALID` cases, отсутствующие данные, coverage gaps.
7. Ссылка на `ExperimentProtocol` и будущие публикации, использующие этот компонент.
8. Остаточные пункты аудита: обновлять только доказанную часть, не закрывать раздел из-за одного теста.
9. Повторное открытие старого проекта и совместимость artifact/cache hash.
10. Достаточные факты для reproduction, без заявления о проверке того, что не запускалось.

Работа считается программно выполненной после успешной проверки по настоящему контракту. Научно подтверждённой — только после независимого сравнения на закреплённых данных; эксплуатационно подтверждённой — только после реальных инженерных сертификатов, которые **не входят** в текущую задачу.

## 9. Источники и обязательные первичные справки

- Репозиторий и документация: `https://github.com/bullygen/planner` (доступность через Codex/рабочую машину установить отдельно); предоставленный 12.10.2026 `docs.zip`.
- SOAP АКЦ ФИАН: `https://github.com/afraerman/soap_development`; `input.cpp`, `control.cpp` конкретного hash; собственные документы `docs/external`.
- НПО им. Лавочкина, БМСС «Навигатор»: `https://www.laspace.ru/ru/activities/products/platformy/bmss-navigadtor/`.
- «Миллиметрон», «Навигатор-СМ»: `https://millimetron.ru/osnovnye-parametry/kosmicheskaya-platforma`.
- Президиум РАН, материалы об «Арке-М» от 21.10.2026: `https://onznews.wdcb.ru/oct26/sovet-ran-po-kosmosu-perspektivy-proektov-spektr-m-i-arka-m.html`.
- NASA reaction wheels: `https://www.nasa.gov/smallsat-institute/sst-soa/guidance-navigation-and-control/`.
- NASA thermal: `https://www.nasa.gov/wp-content/uploads/2025/02/7-soa-thermal-2024.pdf`.
- NRAO baseline sensitivity: `https://science.nrao.edu/facilities/vlba/docs/manuals/oss2022B/bsln-sens`.
- IERS conventions: `https://iers-conventions.obspm.fr/`.
- ReSched published ICLR2026: `https://proceedings.iclr.cc/paper_files/paper/2026/hash/<служебный идентификатор>-Abstract-Conference.html`, public code `https://github.com/XiangjieXiao/ReSched`.
- Decision Transformer (NeurIPS 2021): `https://papers.nips.cc/paper_files/paper/2021/hash/<служебный идентификатор>-Abstract.html`, HF model docs `https://huggingface.co/docs/transformers/en/model_doc/decision_transformer`.
- Podman CDI/NVIDIA: `https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/1.17.6/cdi-support.html`.
- NOAA SWPC current machine-readable solar products: `https://services.swpc.noaa.gov/json/goes/primary/`; NASA SDO access `https://sdo.gsfc.nasa.gov/data/dataaccess.php`.

Все интернет-источники повторно проверять при фактической реализации; дата аудита 26.10.2026. Не использовать публикации и производственные характеристики без distinction между проектной, наследуемой и лётной конфигурациями.

---

# ЧАСТЬ 2: 02_PHYSICS_AND_SCIENCE_SPEC.md

# Физические уравнения, научные модели, численные проверки и неизвестные параметры

**Дата источников:** 2026-10-26. Этот документ задаёт проверяемые математические контракты для реализации, а не объявляет неизвестные инженерные параметры реальными. Нельзя использовать формулу вне указанных предпосылок.

## А. Правило моделирования

Динамику орбиты, ориентации и приводы маховиков в штатной модели рассчитывает **native SOAP** по реальному `SimulatorRequest`. Приведённые ниже выражения используются для: (i) проверки размерности и законов сохранения; (ii) быстрых surrogate/resource расчётов; (iii) независимых аналитических тестов; (iv) работы L4, которую SOAP не выполняет. Когда SOAP позволяет получить величину прямо из своего состояния/выхода, её нельзя заменять внешней «похожей» формулой без режима `fast_estimate` и количественной оценки ошибки.

`flight_confirmed`, `heritage`, `project_published`, `synthetic` — разные типы происхождения. Отсутствующая ёмкость/мощность/инерция/ковариация не равна нулю. `UNKNOWN` проверять до расчёта зависимых метрик.

## Б. Время и состояние

Модель гибридной системы:

$$
\dot x=f_{m(t)}(x,u,t;\theta),\qquad
 x(t_k^+)=R_{e_k}(x(t_k^-),\theta),
$$

где `m(t)` — дискретный режим: exposure/slew/hold/dump/calibration/downlink/idle и т.д.; `e_k` — событие/отказ; θ — параметры. Для каждого действия явно задать интервал `[start,end)` в SI секундах от `epoch_utc`. UTC/TT/UT1 и начальные состояния конвертируются утверждёнными Astropy/ERFA contract, не арифметикой над календарными строками. Не менять стандарт `quaternion=(w,x,y,z)`.

Разные приборы могут иметь разный состав `x`. Для КА нужны position/velocity, quaternion/angular velocity, individual wheel momenta, battery charge, temperature nodes, SSD queues и ground contacts; для наземной сети — angle/slew state и состояние каждой антенны, часы/атмосфера как параметры модели измерения.

## В. Вращение, накопление момента, разгрузка и восстановление

### В.1. Баланс углового момента

Для спутника с жёстким корпусом и маховиками (без детального упругого взаимодействия):

$$
\frac{d}{dt}\Big(\mathbf I\boldsymbol\omega + A\mathbf h\Big)
+\boldsymbol\omega\times\Big(\mathbf I\boldsymbol\omega + A\mathbf h\Big)
=\boldsymbol\tau_{\rm ext}+\boldsymbol\tau_{\rm thr}
$$

в связанной с корпусом системе координат. Матрица осей составлена из единичных столбцов:

$$
A=[\hat a_1,\ldots,\hat a_N].
$$

Здесь `h_i` — осевые моменты маховиков. При удержании с малыми ω и при выключенных двигателях:

$$
A\,\dot{\mathbf h}\approx \boldsymbol\tau_{\rm ext},
$$

с оговоркой о принятой конвенции знака: знак для momenta зависит от определения `h_i` в native SOAP. Проверить её на заведомо известном `hold` с постоянным возмущающим моментом. Ограничения **на каждом роторе**:

$$
|h_i(t)|\le h_{i,\max}.
$$

Простое

$$
\|A\mathbf h\|\le H_{\max}
$$

недостаточно при неизвестных индивидуальных запасах.

Управление `SLEW`: точную длительность и реализованное состояние берём из SOAP. Быстрая таблица переходов может использовать кинематический нижний предел, но должна сообщать свою точность, не называться physical validation. После отказа ротора нельзя считать, что оси `A` и контур управления неизменны.

### В.2. Почему Δv не задаёт время стабилизации

Для импульсных двигателей, расположенных в точках `r_j` от центра масс:

$$
\Delta\mathbf v=\frac{1}{m}\int \sum_j \mathbf F_j(t)\,dt,\qquad
\Delta\mathbf H=\int\sum_j\mathbf r_j\times\mathbf F_j(t)\,dt.
$$

Эти интегралы независимы в общем случае: две противоположные силы могут давать

$$
\Delta\mathbf v=0,
$$

но конечный вращающий импульс

$$
\Delta\mathbf H\ne0.
$$

Время затухания после импульсов дополнительно зависит от жёсткости, демпфирования, профиля управляющих воздействий, пределов маховиков и требуемой точности. **Универсальной физической зависимости времени стабилизации только от приращения скорости нет:**

$$
T=T(\Delta v).
$$

В текущем сценарном контракте присутствует **проектная** эмпирическая политика

$$
T_{\rm stab}[s]=70+14\,\Delta v[\mathrm{mm/s}],
$$

и пессимистическая альтернатива `3600 s`; источник — `docs/L2_scheduler/spacecraft/observations.md`. Это *rule of experiment scenario*, не закон динамики. `delta_v_measure=total/net` указывать явно; две величины отличаются при противоположных импульсах. Native SOAP измеряет `Δv` и остаточные моменты; итоговая последовательность `DUMP → STABILIZE → OBSERVE` проверяется целиком. Новую формулу `T(Δv)` не выводить из пары симуляций.

**Tests:** (a) постоянный внешний момент, аналитический прирост момента; (b) ротор при пределе → infeasible; (c) нулевой `Δv` при ненулевом couple torque; (d) нехватка времени stabilize → L2 repair; (e) native SOAP action outcomes `FLAG=0` не проходят.

## Г. Солнечная радиация и обратное проектирование экрана

### Г.1. Сила от потока фотонов: вывод для плоской площадки

Пусть S(r) — плотность лучистой мощности [W/m²], c — скорость света, k — единичный вектор **направления распространения фотонов к площадке**, **n** — внешняя единичная нормаль освещаемой стороны,

$$
\mu=\max(0,-\hat{\mathbf k}\cdot\mathbf n).
$$

Входящий поток энергии на участок dA:

$$
S\mu\,dA.
$$

Входящий поток импульса:

$$
(S\mu dA/c)\hat{\mathbf k}.
$$

Обозначим долю зеркального отражения `ρ_s`, диффузного `ρ_d`, поглощения

$$
\rho_a=1-\rho_s-\rho_d,
$$

при отсутствии пропускания. Для зеркального отражения направление уходящего фотона

$$
\hat{\mathbf k}_{\rm sp}=\hat{\mathbf k}+2\mu\mathbf n.
$$

Для ламбертовского диффузного отражения средний по полусфере уходящий импульс имеет направление

$$
(2/3)\mathbf n;
$$

этот коэффициент получается интегрированием косинуса угла по ламбертовскому распределению интенсивности.

Баланс входящего и уходящего импульсов даёт:

$$
d\mathbf F=\frac{S\mu\,dA}{c}\left[\hat{\mathbf k}
 -\rho_s(\hat{\mathbf k}+2\mu\mathbf n)
 -\frac23\rho_d\mathbf n\right],
$$

или эквивалентно

$$
d\mathbf F=\frac{S\mu\,dA}{c}
 \left[(1-\rho_s)\hat{\mathbf k}-(2\rho_s\mu+\tfrac23\rho_d)\mathbf n\right].
$$

Сила/момент всего КА:

$$
\mathbf F_{\rm SRP}=\sum_i\chi_i\mathbf F_i,\qquad
 \boldsymbol\tau_{\rm SRP}=\sum_i(\mathbf r_i-\mathbf r_{\rm CM})\times(\chi_i\mathbf F_i),
$$

Коэффициент освещённой доли ограничен интервалом

$$
\chi_i\in[0,1].
$$

Он имеет этот смысл **только если** задан реальный алгоритм self-shadowing; иначе использовать явно объявленное предположение `unshadowed convex model` и ограничить допустимые формы. Солнечная облучённость по приближённому закону обратных квадратов:

$$
S(r)=S_{1AU}\left(\frac{1AU}{r_{\odot}}\right)^2.
$$

Для normal incidence и идеального поглощения

$$
|F|=SA/c;
$$

для зеркального отражения

$$
|F|=2SA/c.
$$

Это обязательный unit-test на знак и коэффициент 2. Уточнять conventions для SOAP `polygons.reflectivity/specularity` по исходному `input.cpp` и расчётному SRP code: **не считать** их напрямую `ρ_s`, `ρ_d` без проверки определения и используемой версии native. Если SOAP покрывает другие процессы отражения/переизлучения, параметризация должна быть сопоставлена или обозначена несовместимой.

Тепловой recoil и анизотропное переизлучение отдельно не входят в предыдущую формулу. При необходимости добавить модель с собственными источниками/допущениями, не скрывать эффект в `rho`.

**Поддерживающие источники:** модуль SOAP `input.cpp` комментирует `Polygons` как центр/нормаль/площадь/reflectivity/specularity; `https://github.com/afraerman/soap_development`. Опубликованная формула силы с absorption/specular/diffuse в Aerospace 2022, 9(9), 498: `https://www.mdpi.com/2226-4310/9/9/498`. Не смешивать знаки разных conventions `sun direction`.

### Г.2. Переменные формы и ограничения

`θ_shape` задаёт панели/узлы сетки/площади/нормали/коэффициенты `ρ_s`, `ρ_d`. Штрафы на `material_overlap`, selfintersection, экранирование научной апертуры, механические envelope, допустимые скорости складывания и mass/center-of-mass вводить **только** если ограничения снабжены геометрическим контрактом или как явно synthetic concept constraints. Ключевой конфликт — форма, снижающая `τ_SRP`, может ухудшить тепловую защиту или научную видимость; это **жесткие constraints**, а не слабые коэффициенты произвольного веса. Поправки массы/центра масс и инерции должны входить в SOAP payload только при моделируемой геометрической/материальной связи; иначе `UNKNOWN geometry mass shift`.

Для задачи P8 оптимизировать например `min max_{S∈schedule_set} max_t max_i |h_i(t)|/h_i,max` и `min expected dumps`, с верификацией SOAP, а не просто `min area`. Научные наблюдения должны сохранять требуемое поле видимости. Точная скаляризация выбирается в протоколе до поиска.

## Д. Солнечные батареи, электропитание и АКБ

Для незатенённой системы с оптимальным наведением (уже принятая владельцем модель):

$$
P_{\rm bus,solar}(t)=S(t)A_{\rm array}\eta_{\rm BOL}(1-d)\eta_{\rm bus}.
$$

Если в будущем будет выбран режим с обычной геометрией панелей, необходимо явное

$$
\mu=\max(0,\mathbf n\cdot\mathbf s_{toSun}),
$$

но **не внедрять его молча** в текущий принятый сценарий. Подстановка heritage-конфигурации `8.17 m² × 0.268 × 0.70 × 1361 W/m² ≈ 2086 W` при `η_bus=1` — иллюстративный расчёт, не подтверждённая мощность «Спектра-М». Мощность полезной нагрузки общего «Навигатора» 600–1150 Вт из открытого паспорта — **другая** физическая величина, нельзя объявлять противоречием без разбора шин/режимов.

Баланс энергии:

$$
\dot E(t)=\begin{cases}
 \eta_{charge}[P_{gen}(t)-P_{load}(t)],&P_{gen}\ge P_{load},\\
 [P_{gen}(t)-P_{load}(t)]/\eta_{discharge},&P_{gen}<P_{load}.
\end{cases}
$$

Границы

$$
0\le E_{min}\le E\le E_{max}.
$$

Если legacy модель хранит заряд в ампер-часах и фиксирует напряжение шины V,
энергия в джоулях выражается формулой

$$
E=3600\,V\,Q_{Ah}.
$$

Это справедливо только при постоянном напряжении; иначе нужно интегрировать V(Q). Нельзя без пояснений переводить 70 Ah в 70 Wh. `P_load=P_base+P_mode+ΣP_action`, при отказах явно обновлять функциональные нагрузки.

**Tests:** constant input surplus/deficit; clipping at max with accumulated `curtailed_energy_j`; crossing minimum retains negative proposal and raises violation; zero/infinite efficiencies reject; continuity under action split.

## Е. Тепловой баланс

Из первого закона термодинамики для изотермического узла тепловой ёмкости C [J/K]:

$$
C\dot T=Q_{internal}(t)+Q_{absorbed,solar}(t)
 +Q_{external}(t)+\sum_j K_{ij}(T_j-T_i)
 -\varepsilon\sigma A_{rad}F_{view}(T^4-T_{sink}^4).
$$

В **существующем одноузловом** `twin/spacecraft/spacecraft_thermal.py` это сокращается до:

$$
C\dot T=fP_{load}+Q_{ext}-\varepsilon\sigma A(T^4-T_{sink}^4),
$$

где `Q_ext` включает заданные внешние поступления/отвод, `F_view=1`. Это физически допустимое приближение одного узла, **не** температура конкретного криоприбора или полный thermal design. Для «Спектра-М» отдельная криогенная ветвь не должна появляться как готовая модель без криогенных характеристик. При необходимости добавлять несколько связанных узлов как новую model_version и калибровать связи; не превращать одно число `T` в 15 «температур приборов» без физики.

Проверки:
1. Без излучения/связей

$$
T(t)=T_0+(Q/C)t.
$$

2. Для

$$
Q>0
$$

радиационное равновесие

$$
T_{eq}^4=T_{sink}^4+Q/(\epsilon\sigma A).
$$

3. Если

$$
Q=0,
$$

`T=T_sink` — стационарная точка.
4. При

$$
T\to T_{lim}
$$

шаг интегратора должен находить и помечать пересечение предела, а не просто конечный узел.
5. Ошибки `C<=0`, `epsilon>1`, `T<0` — типизированные; `unknown parameters` ≠ физически безопасно.

NASA *Small Spacecraft Thermal Systems*: `https://www.nasa.gov/wp-content/uploads/2025/02/7-soa-thermal-2024.pdf`; уже используемый ресурсный контракт — `docs/L3_simulator/spacecraft/simulator.md`.

## Ж. SSD, передача данных, независимые/дублированные каналы

Для каждого логического накопителя i считай **уникальные** байты:

$$
\dot M_i(t)=r_{write,i}(t)-r_{unique\_delivered,i}(t)-r_{lost,i}(t),
 \qquad 0\le M_i(t)\le C_i.
$$

`lost` допустимо учитывать в изменении содержимого при событии необратимой потери группы; не смешивать с действительно доставленными данными. Для двух независимых каналов с полезными скоростями `R_1`, `R_2` при достаточных данных и отсутствии других ограничений `unique rate = R1+R2`; при точном дублировании одной последовательности `unique rate ≤ min(R1,R2)` даже если полный трафик `R1+R2`. В реальных потоках уникальные bytes вычисляются по provenance chunk/stream ID, не по байтам физического трафика. На `FIFO` выбирать старейшую пригодную порцию каждой группы.

Для модели РСДБ записи (без реально выделенного битового потока):

$$
R_{write}[\mathrm{byte/s}]=\frac{f_s\,b\,N_{streams}\,N_{components}}{8},
$$

где `Ncomponents=1 real` или `2 IQ`, дискретность и служебные расходы отдельно. RF bandwidth нельзя автоматически заменить sample_rate. Если известны `sample_rate_hz`, 2 bit/sample, N streams — выполняй формулу; на неизвестной цифровой архитектуре не создавай поток.

Для группировки с аппаратами i и наземными станциями g:

$$
\sum_i y_{ig}(t)\le C_g(t),\quad
 \sum_g r_{ig}(t)\le R_{tx,i}(t),\quad
 r_{ig}=0\ \text{при недопустимом контакте}.
$$

Эти выражения — capacity constraints, а не link budget; фактический `R_tx` определяет антенна/полоса/энергия/допущения канала. Для разных протоколов передачи не придумывать вероятность корректного получения. Время прибытия продукта `d` и его объём должны быть сохранены независимо, чтобы анализировать задержку доставки.

**Age of Information (AoI):** для получателя и вида продукта q определим `u_q(t)` как timestamp генерации **последней доставленной пригодной версии** информации; тогда

$$
\Delta_q(t)=t-u_q(t).
$$

Средний возраст

$$
T^{-1}\int_0^T\Delta_q(t)dt;
$$

максимальный возраст

$$
\max_t\Delta_q(t).
$$

Показатели не существуют до первого полученного продукта без явной политики начального состояния; `null + reason`, не ноль.

**Tests:** 7×52.8TB model fills correctly; two 600 Mbit/s links produce independent 150MB/s and duplicate 75MB/s under no overhead; outage conserves bytes; retransmission counted once; buffer cannot go negative; AoI only resets after delivery.

## З. Геодезический РСДБ и ПВЗ

### З.1. Геометрическое наблюдение

Для плоской волны из направления единичного направления s(t):

$$
\tau_{ab}(t)=-\frac{[\mathbf r_b(t)-\mathbf r_a(t)]\cdot\hat s(t)}{c} + \tau_{atm,b}-\tau_{atm,a} + \tau_{clock,b}-\tau_{clock,a} + \varepsilon.
$$

Это **геометрическое** приближение; IERS рекомендует более полную релятивистскую модель, station deformation etc. Для исследования заявить fidelity. Вращение ITRS↔GCRS — IAU 2006/2000A; использовать Astropy/ERFA + EOP & time provenance, как в `docs/physics/README.md`. Производные по `x_p`, `y_p`, `UT1` брать от **полной** модели наблюдения по выбранной параметризации (finite differences с converged step или аналитика); не вычислять отдельно от simplified Earth rotation.

### З.2. Fisher и мешающие параметры

Для модели

$$
\mathbf y=g(\mathbf p,\mathbf q)+\varepsilon,
$$

$$
C=\mathrm{Cov}(\varepsilon),
$$

локальной линеаризации

$$
J=[J_p,J_q]:
$$

$$
F=J^TC^{-1}J=\begin{bmatrix}F_{pp}&F_{pq}\\F_{qp}&F_{qq}\end{bmatrix}.
$$

После исключения nuisance параметров q (часы, атмосфера) эффективная информация для

$$
p=(x_p,y_p,UT1,\ldots):
$$

$$
F_{p|q}=F_{pp}-F_{pq}F_{qq}^{-1}F_{qp},\qquad
\operatorname{Cov}(\hat p)\succeq F_{p|q}^{-1}.
$$

Если матрица singular или nuisance block неидентифицируем — сообщить `unidentifiable`, ранг/число обусловленности. **Нельзя** добавлять незаявленный ridge/prior для красоты конечного числа. Для ковариации часов/атмосферы использовать подтверждённые стохастические модели (модель из VLBI2010: random walk/integrated random walk clocks, wet atmosphere, thermal delay noise). Шумы коррелированы: диагонализацию без обоснования не делать.

### З.3. Научная проверка

Из синтетических τ восстановить параметры отдельным GLS solver и вычислить RMSE оценки параметра по ensembles; сравнить с Fisher prediction. Разделить formal covariance и empirical error. Успех по требованию «готово <24h» дополнительно включает uplink/downlink/correlation/processing latency, если эти данные/модели есть; отсутствие этих частей означает `science_ready_time_not_evaluated`.

**Источник:** VLBI2010 Progress Report NASA/TM-2009-214180, Sections 2–3, предоставлен в проекте; IERS 2010 ch. 5 and ch. 9. Проверить на аналитическом примере и сравнить простую сессию с baseline sked/uniform sky.

## И. Космическая РСДБ, видности, шум и изображение

Для малых полей яркости I(l, m) при

$$
n=\sqrt{1-l^2-m^2},
$$

базах (u, v, w) в длинах волн:

$$
V(u,v,w)=\iint \frac{I(l,m)}{n}
 \exp\{-2\pi i[ul+vm+w(n-1)]\}\,dl\,dm.
$$

При принятой flat-sky narrow-field аппроксимации допустимо

$$
n\simeq1
$$

и отсутствие w-term, но нужно явно обозначить применимость. Различия space–ground и ground–ground baselines использовать в видностях и beam. Формула шума термической чувствительности **одной комплексной базы** (согласуй определение σ каждой квадратуры):

$$
\sigma_{ab}=\frac{\sqrt{SEFD_a SEFD_b}}{\eta_s\sqrt{2B\tau_{coh}}}.
$$

Длительное наблюдение делится на соответствующие coherence intervals, а не трактуется как одна произвольно длинная когерентная экспозиция. SEFD, B и calibration covariance — входы с provenance, иначе только `geometry_fidelity`.

Для дискретного изображения x, операторов измерения A, данных y и covariance C:

$$
\hat x=\arg\min_{x\ge0}\left\|C^{-1/2}(Ax-y)\right\|_2^2+\lambda\|Lx\|_2^2,
$$

если и только если явно выбран приор L и λ. Регуляризация может улучшить устойчивость численного решения, но **не** доказать идентифицируемость без prior. Измеряй rank, convergence, weighted residual χ², image NRMSE/SSIM/fidelity на held-out sky. `image_peak_normalized_rmse = RMSE(\hat I,I)/max(I)` определяется только при `max(I)>0` и совпадающих координатных сетках; одинаковый flux scale нельзя подгонять после просмотра результата, если методика этого не предусматривает.

На первых протоколах P1 применять несколько простых геометрических форм: двойные/кольцевые/асимметричные источники и модельные динамические snapshots *только при наличии определённых временных законов*. Говорить о «точности восстановления тени чёрной дыры» можно **только** при задаче с объявленными параметрами тени и процедурами их оценивания, а не по общему SSIM.

Сравни `uv-only` surrogate, `dirty beam`, `noise-aware estimator`, exact full image evaluation. Публикуй tradeoff cost/quality and domain shift. **Источники:** NRAO baseline sensitivity `https://science.nrao.edu/facilities/vlba/docs/manuals/oss2022B/bsln-sens`, `docs/L4_science/spacecraft/interferometry.md`, исходные статьи проекта.

## К. Single Dish: научный результат без выдуманных приоритетов

Для наблюдения с измерительным прогнозом

$$
\mathbf y_i=g_i(\boldsymbol\psi;t_i,\nu_i,\theta)+\varepsilon_i
$$

используйте Fisher

$$
F_i=J_i^TC_i^{-1}J_i
$$

или другую **согласованную с прибором** метрическую функцию (например, ожидаемая thermal noise после нужной полосы/экспозиции). В случае независимости данных

$$
F_{program}=\sum_{i\in executed,usable}F_i.
$$

При корреляции шумов нужна полная совместная covariance, простая сумма неверна.

Ограничения времени, slew, stop/hold, накопителей, тепла, мощности и dump остаются hard или пользовательскими risk policies. Выделяйте научную метрику и инженерные запасы в Парето независимо; `completion_fraction` не называйте эквивалентом научной информации.

Для конкретных научных приборов «Спектра-М» открытые требования к диапазонам/свойствам находятся на `https://www.millimetron.ru/osnovnye-parametry/nauchnaya-apparatura`, но **не определяют автоматически** SEFD/потребление электроэнергии/дисперсии измерения выбранной конфигурации. Если параметры не найдены — согласованные синтетические диапазоны и честная sensitivity study.

## Л. «Арка-М»: событие, наблюдение и доставка

Согласно опубликованному РАН 21.10.2026 проектному описанию: основной аппарат на платформе «Навигатор» вблизи L1 с несколькими солнечными приборами, суточной передачей данных на РТ-22; отделяемый ОАИМ с отдельным непрерывным радиоканалом и целевой доставкой данных ≤5 минут. Это **две ветки ресурсной/коммуникационной модели**; связь не обязана иметь одинаковые графики/ёмкости.

Сценарий `SolarEvent` описывает `[start,end]`, event class, измеримый threshold и источник (например, NOAA SWPC/GOES X-rays, NASA HEK, с сохранённой версией каталога). Для множества валидных инструментальных интервалов O метрика покрытых событий определяется по явному правилу `detect(e,O, instrument_response)`: если чувствительность/длительность экспозиции/порог прибора не задан — **возможность регистрации unknown**, нельзя просто объявлять попадание события во временное окно физическим обнаружением. Измеряй fraction structurally covered, science-detectable (где модель известна), time to first delivered detection and AoI.

Для опорного аналитического теста регулярной выборки через период Δ и событий длительности L, при равномерно случайной фазе начала и идеальном мгновенном обнаружении:

$$
P(capture)=\min(1,L/\Delta).
$$

Это **только** toy benchmark. У реальных solar events фаза, длительность и условная выявляемость не обязаны быть независимыми.

**Каталоги:** `https://services.swpc.noaa.gov/json/goes/primary/`, `https://sdo.gsfc.nasa.gov/data/dataaccess.php`, NASA DONKI `https://ccmc.gsfc.nasa.gov/tools/DONKI/`. Зафиксировать snapshot downloaded file/hash, а не запрашивать живой каталог при каждом воспроизведении.

## М. Неопределённость, робастность и научное сравнение

Пусть S — расписание, θ — неизвестные инженерные параметры из множества Θ,
а J(S, θ) — научная функция потерь при **допустимом** исполнении.
Номинальная задача:

$$
\min_S J(S,\theta_0).
$$

Робастная задача учитывает все допустимые значения параметров:

$$
\min_S\max_{\theta\in\Theta}J(S,\theta),\qquad
 g_j(S,\theta)\le0\quad\forall\theta\in\Theta.
$$

Если существует сценарий с недопустимым планом, политика должна отдельно указать `repair`, `infeasible penalty` или отказ; не использовать значение научной метрики неисполненных действий.

Шанс-ограничения

$$
P(g_j(S,\theta)\le0)\ge1-\alpha
$$

разрешены только при **заданном обоснованном** распределении p(θ); частоты отказов нельзя оценивать из произвольной квоты моделирований.

Для sensitivity по параметру `θ_i` при численной perturbation `δθ_i`:

$$
D_i Q\approx\frac{Q(S,\theta+\delta e_i)-Q(S,\theta-\delta e_i)}{2\delta}.
$$

Это производная качества *фиксированного S*. Для полной задачи с re-optimization оцени

$$
Q^*(\theta)=\max_{S\in\mathcal F(\theta)}Q(S,\theta);
$$

не путать производные и эффекты изменения оптимального решения. Если S*(θ) дискретно перескакивает, finite difference может быть нестабильным — публикуй изменение winner и границы перехода вместо фиктивной гладкой производной.

При сравнении двух алгоритмов использовать **одинаковую** реализацию входных случайных процессов и фиксировать как

$$
\Delta_j=Q_A(\omega_j)-Q_B(\omega_j).
$$

Доверительный интервал строится по независимым *единицам эксперимента* (families/episodes), не по коррелированным слотам одной миссии. Не использовать training samples в validation thresholds.

## Н. Производительность и аналитические вычислительные оценки

- Наземная сеть N станций: за один успешный скан C(N,2)=N(N−1)/2 баз; при D задержках полная float64 covariance занимает не меньше

$$
8D^2
$$

bytes без overhead и копий; dense Cholesky имеет кубическую сложность в D. Проектировать block/sparse covariance при реально проверенной структуре шума, не объявлять независимость baseline noise без модели.
- Imaging dense operator для `Nvis×Npix` complex128 — минимум

$$
16Nvis Npix
$$

bytes до solver buffers; заранее проверять размер и квоты. Большие задачи требуют матрично-свободного вычислителя или достоверного accelerated backend; GPU ускоряет только измеренную реализацию.
- Full SOAP prefix replay до K окон имеет потенциальную повторную стоимость `1+2+…+K`; оптимизировать reuse с fingerprint по prefix, но не заявлять stateful restore, которого upstream не имеет.
- Одна A100 40GB — фактическая VRAM определяется `nvidia-smi`, mode/MIG и соседними процессами; 256 CPU — доступная affinity/cgroup, не число одновременно оптимальных SOAP workers. Benchmark должен измерить throughput.

## О. Контрольные тестовые задачи, запрещающие «красивые, но неверные» результаты

1. `SRP plate`: поглощение нормального луча — `SA/c`, зеркало — `2SA/c`; два противоположных симметричных плеча дают согласованный суммарный момент.
2. `Thermal node`: постоянный приток без излучения, радиационное равновесие и crossing max K.
3. `Battery`: постоянный заряд/разряд и неутраченная энергия с учётом КПД и `curtailment`.
4. `Memory`: независимая и дублированная пара 600 Mbit/s, FIFO, loss vs delivery, no negative occupancy.
5. `Wheel`: constant external torque trace, saturation per wheel, recuperation, dump+stabilize with native SOAP status.
6. `Geodetic`: простой двухпараметрический full-rank linear GLS vs Fisher; rank-deficient geometry returns unknown, no fabricated finite uncertainty.
7. `Interferometer`: точечный источник в фазовом центре, симметричные uv samples, noiseless inverse on tiny grid; complex noise scaling with

$$
1/\sqrt{B\tau}.
$$

8. `Solar event`: регулярная toy cadence known capture fraction, missing detector response does not claim physical detection.
9. `Robust`: сдвиг двух параметров меняет ranking, solver/analyst обнаруживает reversal; worse-case infeasible plan not called robust.
10. `ML`: high pixel accuracy plus violated hard constraints must fail; corrected/warm-start schedule independently checked and scored.
11. `SOAP`: validate/propagate with full payload, version/hash changed => stale cache; native timeout / `NO PLAN` => no validation.
12. `Units`: input values with unknown unit, stale epoch, mismatched quaternion, unset noise covariance cause typed errors.

## П. Известные границы незнания (не заполнять догадками)

- Реальные параметры `Navigator-SM`/«Арка-М»: индивидуальные inertia tensor, wheel/actuator limits, солнечные панели, реальные батареи и тепловые характеристики, payload power and receiver SEFD, криогенное регулирование.
- Надёжность: подтверждённые вероятности отказов и зависимости узлов, перечень и время штатного FDIR.
- Научная «оптимальность» для изображения чёрной дыры без зафиксированного класса sky models, coherence and calibration covariance.
- Реальное время готовности продукта ПВЗ без учёта correlator/telemetry/processing stages.
- Полный тепловой envelope солнечного экрана, constraints deployability и mechanical qualification.
- GPU availability и реальное число разрешённых CPU внутри production Podman до измерения.
- Независимый SOAP native state checkpoint; существующий adapter явно его не объявляет.

Для каждого отсутствующего параметра агент сначала ищет первичный источник, затем фиксирует `UNKNOWN / source not found / date / search query`. Если research нужен математически, создаёт синтетический **диапазон для исследования** с явным rationale и проверяет зависимость вывода от него. Никогда не подменяет такой диапазон фактом о реальном КА.

---

# ЧАСТЬ 3: 03_UX_UI_SPEC.md

# Отдельное ТЗ по UX/UI для исследователя

**Дата:** 2026-10-26. **Статус:** спецификация доработки существующего интерфейса, не самостоятельный макет.
**Референсы:** приложенные пользователем `SKILL.md` («economic-interface-designer») и `CODEX_DESIGNER_SYSTEM_PROMPT.md`. Эти документы являются **методическими источниками для UX**, а не основанием навязать космическому ПО экономические сущности. Приоритет существующих вычислительных контрактов, научной достоверности и доступности выше стилизации.

## 1. Цель интерфейса

Учёный, не изучавший внутреннее устройство ПО, должен суметь: выбрать исследовательскую задачу → увидеть нужные для неё исходные данные и степень их подтверждения → определить гипотезу/настройки → запустить расчёт → наблюдать фактический ход → сравнить результаты → воспроизвести расчёт и экспортировать данные для статьи.

Проверяемая цепочка: **состояние исследования → возможность/проблема → действие → ожидаемые последствия → подтверждённый результат**. Не представлять эту цепочку как пять декоративных карточек на каждом экране.

UX проектируется вокруг крупных backend-модулей L1–L4 и training, описанных в документации: для них нужны общие редакторы, действия и представления, которые переиспользуются восемью сценариями. Не делать восемь разных интерфейсов, не превращать каждый plugin или Python-класс в отдельное окно и не выводить сотни технических knobs на главный экран. Пользовательские подписи описывают задачу модуля; технический ID доступен в подробностях. Все решения UI должны соответствовать текущим `Plugin View Schemas`, `MSB/run_task`, `ScenarioTask`, сохраняя существующие функции.

У ПО нет собственного названия, логотипа и рекламного оформления. В интерфейсе и описаниях оставлять только поля, действия, статусы и пояснения, связанные с исследовательской задачей. Не добавлять слоганы, рекламные карточки, брендовые заголовки и декоративные блоки. Названия проектов, научных задач, приборов и методов сохранять как предметные данные.

### 1.1. Обязательные уточнения владельца от 3 ноября 2026

После реализации основных backend-моделей сценарии и UX должны одновременно удовлетворять четырём требованиям:

1. Минимизировать уникальные окна и UI-модули, применяемые только в одном-двух из восьми сценариев. Различия сценариев задаются данными, схемами, составом общего рабочего пространства и встроенными представлениями результатов.
2. Для стандартного пути каждого модуля минимизировать число открываемых окон, кликов, переходов по меню и обязательных заполнений. Измерять их по реальным маршрутам P1–P8; не сокращать путь подстановкой вымышленных физических defaults или скрытием UNKNOWN.
3. Обеспечить прямое редактирование сценария и расписания по образцу календарного взаимодействия Google Calendar: создавать и менять элементы на рабочей поверхности, переносить и изменять длительность, копировать и редактировать повторения, открывать параметры на месте. Доступны клавиатурный эквивалент, отмена/возврат правок и история версий. Сохранённое исполнение остаётся неизменным; правки входа требуют новой проверки.
4. Основой UX служат крупные L1–L4 + training модули. Меню, кнопки и варианты панелей не размножаются по сценариям. Каждая кнопка входит в понятную категорию связанных действий; отдельно стоящая кнопка без такой категории считается дефектом дизайна. Основное действие тоже находится внутри группы, а не вне общей структуры.

Подробная карта общих компонентов, взаимодействий и критериев проверки:
[Единое рабочее пространство сценариев](SCENARIOS.md).
Это требования к реализации; их запись в документации не закрывает W11.

## 2. Роли и главные сценарии

**Основной пользователь:** научный сотрудник, формулирующий эксперимент, понимающий физический смысл наблюдений, но не обязанный понимать GDS/NSGA-II, CUDA, `SOAPConnector`, схемы JSON и контракты микросервисов.

**Дополнительный пользователь:** разработчик численного метода и ответственный за вычисления; ему требуются математическая модель, источники параметров, отладка, логи и контроль лимитов.

Обе роли используют одну систему; сложность раскрывается по запросу, а не через два несовместимых продукта.

Ключевые маршруты:

| Сценарий | Триггер и текущая информация | Главное действие | Проверяемое завершение |
|---|---|---|---|
| Новый исследовательский прогон | Новый проект / открытый проект, версия модели и список имеющихся данных | `Создать эксперимент` | Сохранён `ExperimentProtocol`, начальный manifest, понятный следующий шаг |
| Быстрый расчёт | Данные и паспорт модели готовы, выбран научный критерий | `Рассчитать` | Статус `завершён`, доступен артефакт с метриками и проверками |
| Исправление несовместимого расписания | Виден конфликт, его момент и ресурс | `Открыть ограничение` → `Исправить и повторить` | Новый branch/run, исходный эксперимент сохранён |
| Неполная физика | Известно, какая подсистема или SOAР-проверка недоступна | `Посмотреть допущения` / `Уточнить параметры` | Имеются типизированные `UNKNOWN` и coverage без фальшивого `VALID` |
| Сравнение гипотез | Две/несколько серий с одинаковой семантикой метрик | `Сравнить результаты` | Парные метрики, интервалы разброса, фактические вычислительные затраты |
| Публикация | Завершённая серия, provenance и разрешённый научный вывод | `Экспортировать результаты` | CSV/JSON, TeX tables, SVG/PDF figures + скрипт воспроизведения |
| Обучение модели | Подготовленный dataset и зафиксированные split | `Обучить` | Checkpoint, модельный паспорт, тесты OOD, расход GPU/CPU |
| Shape design | Параметризованный экран и ограничения в проектном режиме | `Исследовать варианты` | Геометрические варианты, SOAP подтверждение SRP, Парето и ограничения применимости |

## 3. Информационная архитектура — максимум четыре основных области

**Главная навигация в текущем интерфейсе:**

1. **Исследования** — библиотека проектов, создание, импорт, дублирование/ветвление и открытие. Ровно один объект исследования выделен как текущий; сразу видны название, научная цель, последнее действие, дата последнего проверенного результата.
2. **Эксперимент** — научная задача, состав объектов (КА, антенны, каталог, орбита), паспорт параметров/источников, ограничения, методы и экспериментальный план. В этой области задаётся вход, не запускается скрытая физика.
3. **Расчёты** — очередь, лимиты, ход L1–L4 внутри *подробностей* работы, отмена/повтор, переход к ошибке. Критично различать поданную заявку, реально исполняющийся процесс и закончившийся артефакт.
4. **Результаты** — научные метрики, расписания, состояние ресурсов, Pareto/robustness, сравнение и экспорт.

Отладчик/разработчик получает раскрываемую панель **Дополнительно**: `MSB журнал`, `JSON/контракты`, `SOAP telemetry`, `GPU/CPU`, `параметры алгоритмов`, `версии`, `Trace`, `validation`. Не скрывать критические научные предупреждения внутри этого раздела.

Если существующий интерфейс имеет дополнительные вкладки, не удаляй их вслепую. Составь карту старых действий → новых расположений и поддержи прямые ссылки на них.

### 3.1. Главный экран (проект открыт)

Первый экран отвечает без чтения инструкции:

- **Что исследуем?** Имя проекта, предмет (`Спектр-М / КРСДБ`, `Навигатор-СМ / Single Dish`, `наземная РСДБ`, `Арка-М`, `группировка`, `обучение`, `геометрия экрана`) и научная цель.
- **С какими данными?** Названия и версии каталога, параметрического паспорта, эпохи UTC; по каждому неизвестному параметру явно видна категория `не подтверждён`.
- **Что уже сделано?** Последний опубликованный run, статус, дата, оценки ресурса/качества и недоступные проверки.
- **Что делать дальше?** Главное подписанное действие внутри понятной группы: `Указать исходные данные`, `Настроить эксперимент`, `Запустить расчёт`, `Посмотреть результаты` или `Исправить проблему`.

Предельный UX-ориентир: одна **основная** кнопка действия и не более двух **дополнительных** контекстных на обычном экране. Это не ограничение количества научных операций: остальные находятся у релевантных объектов и в раскрываемых деталях. Не дублировать `Запустить` в каждой панели.

### 3.2. Мастер настройки (не модальное препятствие)

Создание проекта состоит из четырёх понятных шагов: `Научная задача` → `Данные и модель` → `Цель и ограничения` → `Проверка и запуск`.

Использовать мастер как **навигационную последовательность внутри существующей страницы**, с сохранением черновика и возможностью вернуться к шагу. Не создавать десять модальных подтверждений. Для опытного пользователя разрешить редактирование всех данных на одном экране, без скрытой принудительной последовательности.

При выборе научной задачи показывать короткое описание проверяемого научного результата, а не название Python-плагина.

Шаблоны задач: `Изображение РСДБ`, `Наблюдения одной тарелкой`, `ПВЗ и сеть антенн`, `Мониторинг Солнца`, `Доставка научных данных`, `Обучение планировщика`, `Адаптация decision model`, `Оптимизация экрана`. Для последних трёх на первом шаге можно отображать, что нужны уже завершённые корректные эксперименты/датасет и проверка физических моделей.

### 3.3. Настройка моделей и неопределённости

У каждого числового параметра показывать **физический смысл, единицу, значение, тип источника**. Дополнительные детали: источник, дата, метод оценки, интервал, применимость к модификации `Навигатор`/`Навигатор-СМ`/`Арка-М`.

Пример подписи: `Эффективная площадь солнечных батарей — 8,17 м² · модельный параметр, по наследуемой конфигурации; не подтверждён для Навигатора-СМ`.

**Синтетический/демонстрационный режим** виден постоянно, когда есть данные `synthetic`/`user_assumption`; не писать `реальные характеристики аппарата`.

По умолчанию показать только параметры, которые требуют внимания: отсутствуют, вышли из диапазона, существенно влияют на выбранную научную метрику или заявлены как hard constraint. Раздел `Все параметры` раскрывает десятки полей с поиском по физическому названию и фильтрацией по узлам `ориентация`, `энергия`, `тепло`, `память`, `канал`, `прибор`, `антенны`.

Для `UNKNOWN` предложить действия `Задать значение`, `Задать диапазон`, `Использовать модельный сценарий` или `Оставить неизвестным`, если вычисление допускает частичный результат. Не подставлять нуль молча.

### 3.4. Экран научной цели

Первым показывать **что максимизируется/оценивается в науке**: ошибка восстановления изображения, RMSE/ковариация ПВЗ, научная чувствительность, доля достоверных событий, свежесть данных, ошибка/стоимость обученного планировщика, момент/ресурс проекта.

К каждому критерию: единица, направление оптимизации, операционное определение, сведения о наличии входных данных. Заменить безликий `quality=0.86` на физический показатель; если метрика proxy, писать `приближённый показатель`, а не `научное качество доказано`.

При изменении цели не переинтерпретировать старые результаты: система создаёт новую версию протокола.

## 4. Удобная работа с результатами

**Первичный экран:** компактное резюме (один научный показатель/сравнение с baseline, допустимость, расходующиеся ресурсы, версия модели). Значимый конфликт всегда рядом с применимым действием.

**Детали по требованию:**

- **Расписание:** масштабируемая временная шкала с отдельными типами `OBSERVE`, `SLEW`, `DUMP`, `CALIBRATE`, `LOCK`, `DOWNLINK`, `IDLE`. Между двумя наблюдениями показывать реальные/оценочные времена переориентации, не пытаться извлекать их из веса GDS.
- **Ресурсы:** взаимно синхронизированные по UTC диаграммы `Q аккумулятора`, `P солнечных панелей/нагрузки`, `T узлов`, `SSD`, `скорость/объём передачи`, `покомпонентный момент маховиков`; подсветка любого перехода к пределу; различать `из SOAP`, `модельный расчёт`, `не вычислено`.
- **Многокритериальный поиск:** интерактивный Парето-график, точка расписания связана с Ганттом, строкой метрик, provenance, feasibility и возможностью открыть параметры. Некорректные точки не маскировать как обычные.
- **Неопределённость:** полоса диапазона/квантили для предположений, распределение результатов по сценариям отказов; явно фиксировать режим `без обоснованных вероятностей`.
- **Наука:** карта (u, v), изображения и остатки (КРСДБ); ошибки xp/yp/UT1 и ранги (EOP); графики научной ценности (Single Dish); события/задержки (Солнце); уникально доставленные данные/AoI (fleet); обучение/validation/test+OOD (AI); границы геометрии и теплового ограничения (shape).
- **Протокол:** источники, изменённые допущения, входы, методы, baselines, количество выполненных повторов, статус каждого.

**Точность визуализации:** единицы, временные зоны UTC, интервалы [start,end), легенды и линии нормативных/модельных пределов; отдельные значки/подписи для факта, вычисленной оценки и неизвестного. Информация не должна зависеть только от цвета.

Для большого числа кривых использовать фильтры и целевые подробности вместо показа всех линий сразу; критические нарушения — всегда видны.

## 5. Подтверждения, статусы, ошибки и управление вычислениями

### 5.1. Состояния длительных заданий

Ни одна кнопка не заявляет успех до завершения вычисления. Поддержать различение:
`черновик` → `в очереди` → `проверка входов` → `выполняется` → `проверка результата` → `завершён` / `не завершён` / `отменён` / `частично проверен`.

В подробностях: `какой модуль`, `сколько реально израсходовано времени, CPU, RAM, GPU`, `сколько физических SOAP evaluations` и `какие результаты уже опубликованы`; **не обещать точный ETA**, если для него нет измеренной модели.

`UNKNOWN` — самостоятельный критический статус: `не удалось доказать`, и причина (`нет модели приборов`, `SOAP timeout`, `отсутствует датчик`, `недостаточно исходных параметров`), после чего конкретное действие (`указать диапазон`, `перезапустить на сервере`, `изменить горизонт`). `INVALID` — найдено нарушение. `NOT_AVAILABLE` — проверка не предусмотрена/не поддерживается. Эти статусы не должны сводиться к красному/зелёному.

### 5.2. Вычислительные квоты

Обычный учёный видит кратко: `быстрая оценка` / `полный расчёт` / `научная оценка`, а также *предварительную* информацию о потребности в ресурсах, если можно оценить. Разработчик раскрывает конкретные лимиты CPU, wall, RAM, GPU VRAM и max SOAP calls. Запрещать запуск с несовместимым аппаратным/модельным ресурсом до постановки в очередь; сохранять reason и путь исправления.

Одна NVIDIA A100 должна учитываться как **один общий ресурс**: две кнопки `Обучить` в разных вкладках не запускают конкурирующее обучение без подтверждённой политики допуска. Серверные статусы — факт из backend/resource supervisor, не симулированные полоски загрузки.

### 5.3. Отмена, повтор, ветвление

- `Остановить` останавливает активные вычисления, не удаляет опубликованные артефакты и не переписывает результаты.
- `Повторить` использует исходный snapshot и seed или показывает, что меняется; при новом seed создаёт отдельный run.
- `Изменить параметры и повторить` создаёт immutable branch, который явно связан с исходным экспериментом.
- Подтверждения требуются только для необратимых операций (реальное удаление), а не для каждого просмотра/масштабирования/сохранения черновика.
- При обрыве связи браузера исполнение на сервере и результаты остаются; после возвращения UI восстанавливает состояние по manifest.

## 6. Матрица восьми сценариев: что показывается первым

| Сценарий | 3–4 исходных решения, видимых сразу | Результат на первом экране | Дополнительно |
|---|---|---|---|
| КРСДБ | источник/семейство, наземная сеть, время, метрика качества | качество изображения vs baseline, `uv` и ошибки | калибровки, когерентность, частота, imaging parameters |
| Single Dish | каталог, период, ресурсный паспорт, научный критерий | выполненные наблюдения, ресурсная допустимость, научная оценка | пороги маховиков, разгрузка, нагрузка, SOAР |
| ПВЗ | каталог квазаров, станции, 24-часовой горизонт, критерий ошибки | σ/empirical RMSE EOP, устойчивость к отказам | атмосфера, часы, корреляции, rank |
| Арка-М | профиль аппарата/отдельный ОАИМ, cadence, data strategy | пропущенные события и задержка информации | датчики, каналы, суточный RT-22, event catalog |
| Группировка | КА/приёмные станции, horizon, data classes, срок | доставленный уникальный объём/АоI | маршруты, станции, приоритеты, retry |
| Transformer | тип датасета, размер модели, цель, compute budget | test validity/science/baseline, GPU utilisation | архитектура, split, tokens, weights, training loss |
| Decision model | checkpoint/license, dataset, target return, split | качество vs scratch and baseline | fine-tuning hyperparams, OOD, inference |
| Экран | параметрическая форма, площадь/масса, оптика, программа | Парето момента/тепла/науки и bounding feasibility | mesh, face normals, отражение, SOAP delta |

Шаблоны — научные шаблоны протокола, не hardcoded UI with article IDs. Как минимум представления параметров и метрик формируются из plugin descriptor/JSON schema; сложные визуализации могут иметь зарегистрированные отдельные view widgets.

## 7. Дизайн-система и доступность

- **Язык:** научный русский по умолчанию, допускается английская терминология при ясной локализации; «Запустить расчёт» вместо `run_task`, «Проверка динамики» вместо `layer3`.
- **Типографика:** единицы СИ, локализованные числа, значения/пределы выровнены; моноширинный шрифт только там, где читаются JSON/ID/формулы.
- **Визуальная плотность:** показатели сгруппированы; критические статусы всегда на виду, технические детали по запросу. Не добавлять модные стеклянные панели, карусели, лишние иконки или анимацию.
- **Клавиатура:** табуляция по логичному порядку; фокус, Escape, Enter, доступная легенда, ввод чисел с валидацией единиц и предсказуемым поведением, экспорт без перетаскивания.
- **Состояния:** empty/data-loading/partial-data/offline/stale/error/unauthorized/long-run/unsupported, не маскировать заглушками с красивыми числами.
- **Адаптивность:** при узком окне области сворачиваются и прокручиваются, критическая информация и основные кнопки не пропадают. На обычном широком мониторе удобно сопоставить Гантт и ресурсную кривую без десятка переходов.
- **Безопасность:** никакого исполнения Python/PDDL из свободного текстового поля, если такой возможности нет в авторизованном backend; URL, файлы и сценарные конфигурации передаются через существующие контрактные валидаторы.

## 8. Порядок разработки UI для Codex

**UI-0. Исследуй исходную систему**, создай `docs/temporary/UI_AUDIT.md` (маршруты, текст, действия, состояния, JS компоненты, тесты, текущие подтверждения). Не удаляй существующие действия до составления карты замены. Зафиксируй 5–8 действительных пользовательских сценариев.

**UI-1. Сначала P0**: неочевидный `UNKNOWN`/`INVALID`, неуказанная дата/временная зона, скрытый provenance параметра, опасное замещение SOAP данных, отображение поддельной научной метрики, переподписка GPU, ложный успех.

**UI-2. Затем P1**: единая структура `Исследования / Эксперимент / Расчёты / Результаты`, контекстный основной CTA, простой мастер настройки и понятные ошибки с переходом к источнику.

**UI-3. Затем P2**: графики сравнения, интерактивный Гантт с ресурсами, массовый экспорт, шаблоны протоколов, быстрые настройки.

**UI-4. P3 только после исследований**: эстетика, отступы, не влияющие на принятие решения детали.

В UI-only изменениях не ломать compute/physical models, публичные API, event semantics и версии artifacts. Если для UX требуется новая backend функция — сделать отдельное изменение согласно части 1 этого ТЗ, не маскировать его под косметику.

## 9. Критерии приёмки и реальные тестовые маршруты

Тестировать по действительному backend в Podman, а на локальной машине — на маленьких fixtures без тяжёлых SOAP/GPU запусков.

1. Незнакомый с UI учёный на открытой странице за **10–15 секунд** должен получить ответы: что исследуется, актуальна ли информация, есть ли блокирующая ошибка, какой следующий шаг. Это критерий *проверки*, а не заявление о состоявшемся тестировании людей.
2. За основной путь `создать/открыть → выбрать научную задачу → загрузить данные → настроить → запустить → увидеть научную метрику` не требуется посещать developer console/JSON editor.
3. Показаны исходные единицы и `UNKNOWN`, отсутствие SOAР/electric/thermal readiness должно приводить к честной неполной оценке, не к зелёному результату.
4. При исправлении одного параметра не теряются другие, создаётся branch/run, исходный артефакт остаётся.
5. Подходящие тесты из web/Playwright (если установлен) или текущего тестового стека проверяют все восемь сценариев для common surfaces, ошибки, клавиатуру, экспорты, cross-links schedule↔metrics, узкое окно и отказ сети.
6. Модульная визуализация работает для зарегистрированной новой научной метрики **без переписывания главной страницы**.
7. Подтверждены реальные операции stop/pause/resume в пределах существующего backend; если pause не поддерживается — кнопки нет и `не поддерживается` видно в интерфейсе.
8. Проверено, что привычные существующие действия доступны в новых расположениях; документировано, какие тексты и семантики сохранены.

**Отчёт агента:** `docs/temporary/VALIDATION.md` с наблюдаемыми исходными проблемами, изменениями, работавшими до/после routes, протестированными состояниями, скриншотами при доступном браузере и ограничениями. Не выдавать визуальные гипотезы за usability-тесты с людьми.

---

# ЧАСТЬ 4: 04_CODEX_EXECUTION_PROMPT.md

# ГОТОВЫЙ ПРОМПТ ДЛЯ АГЕНТА CODEX: реализация технического задания

Ты — ведущий научный разработчик ПО, специалист по численным методам, планированию, астрономии и физике космических аппаратов, отвечающий за **доработку существующего кода** и воспроизводимые вычислительные эксперименты. Работай непосредственно в текущем checkout проекта; не создавай параллельный новый репозиторий/монолит и не заменяй исходную архитектуру MSB.

## Обязательные документы для чтения

1. Часть 1 этого ТЗ — главный контракт, 8 статей, 13 work packages W00–W12, роли L1–L4, архитектура и инфраструктура.
2. `02_PHYSICS_AND_SCIENCE_SPEC.md` — выводимые и проверяемые уравнения физических и научных моделей, критерии непротиворечивости, источники и неопределённые параметры.
3. `03_UX_UI_SPEC.md` — отдельное UX/UI ТЗ, адаптация принципов из `SKILL.md` и `CODEX_DESIGNER_SYSTEM_PROMPT.md` для учёных.
4. Документы **из реального текущего checkout**: `docs/temporary/goal/CURRENT.md`, `docs/temporary/goal/CURRENT.md`, `docs/temporary/goal/CURRENT.md`, `docs/architecture/README.md`, `docs/external_modules/*`, `docs/physics/*`, `docs/L1_optimizer/*–docs/L4_science/*`, `docs/deployment/*` и существующие README/тесты/сценарии.

Если четыре файла ТЗ доступны отдельно от корня репозитория, получи их из явно указанного пользователем места, сохрани в `docs/research/requests/2026_10_revision/` в качестве исходного immutable задания. Не подразумевай их наличие по несуществующему пути.

## Научная и инженерная цель

Необходимо обеспечить **все восемь направлений**: космическая РСДБ imaging, Single Dish «Спектра-М», наземная РСДБ/ПВЗ, солнечный мониторинг «Арки-М», передача данных группировки, обучение трансформера, адаптация готовой decision model, параметрическая оптимизация солнечного экрана. Общие алгоритмы, ограничения, ресурсы, научные inverse models, датасеты и отчётность реализуются один раз в соответствующих слоях/плагинах и используются композиционно.

Эксперименты должны давать **научные** метрики, а не только occupancy/Gantt. Выдача «научная статья готова» запрещена без конкретных вычислительных результатов, baselines, uncertainties, controls, reproducibility.

**Жёсткие рамки:** БМСС «Навигатор» и отдельный паспорт проектного «Навигатора-СМ»; SOAP АКЦ ФИАН — основной источник динамики орбиты/ориентации (native API и существующий Python adapter); электричество, тепло, SSD и коммуникации — обязательные time-dependent ограничения; target — существующий сервер Podman с заявленными 256 CPU-ядрами и единственной NVIDIA A100 40GB. Уточняй фактически доступные cgroup CPU/GPU и VRAM; не включай CUDA без подтверждения; не запускай тяжёлые задания на локальной машине.

Не называй смоделированный КА «лётно сертифицированным». Отделяй данные источников (`project_published`, `heritage`, `synthetic`, `unknown`) от подтверждённой конфигурации. **Не изобретай значения отсутствующих параметров и не скрывай предупреждения о приближениях.** Для данных с неизвестными значениями вводи проверяемый диапазон, маркированный synthetic scenario или возвращай `UNKNOWN`. Изменение физической модели требует формального уравнения, единиц, источника, аналитического малого теста и сравнения там, где возможен эталон.

## Запрещённые решения

- Не переписывай ПО на новый фреймворк и не разделяй его на восемь несвязанных web apps.
- Не копируй научные модели/ресурсные балансы внутрь каждой статьи. Не вписывай названия миссий в domain/MSB core.
- Не делай обход SOAP произвольным упрощённым интегратором, когда объявляешь SOAP-dynamic valid; упрощённые модели — лишь `fast_estimate` и имеют статус модели.
- Не объявляй `UNKNOWN`, `NOT_AVAILABLE` или mock результатов успешно подтверждёнными.
- Не завышай характеристики ordinary Navigator до Navigator-SM и наоборот. Не превращай проектные цифры в лётные.
- Не запускай 256 многопоточных процессов с 256 BLAS threads каждый и две неограниченные GPU jobs на единственной A100.
- Не удаляй существующие полезные функции UI ради минимализма. Не превращай UX в копию внешнего Apple/стеклянные панели без смысла.
- Не обосновывай физические уравнения и численные параметры «как обычно». Проверяй первоисточники. Если web недоступен, фиксируй пробел и не подделывай ссылку.
- Не запускай в локальном 1GB окружении тяжелые SOAP/GPU/долгие end-to-end сценарии; соблюдай `scripts/local_check.py` и серверный compute policy.

## Порядок исполнения — без промежуточных остановок на вопросы, если можно продолжать безопасно

### Итерация A. W00 — audit, инвентаризация и совместимость

1. Осмотри настоящий git checkout (текущие состояние/коммит, реальные каталоги); проверь версии локальной документации, поищи соответствующие определения классов/плагинов/сценариев/тестов.
2. Построй matrix `P1..P8 → необходимые W## и компоненты → реальные файлы → тесты → прогон → степень готовности`.
3. Создай `docs/temporary/goal/CURRENT.md` с разделением `existing_verified/existing_unverified/partial/missing`.
4. Запиши текущие предпосылки MSB, публичные имена API, семантику run states, SPA actions, schema migrations, даты эпhemeris, native SOAP lock. Исправляй только доказанные ошибки.
5. Сохрани старую пользовательскую функциональность и артефакты/обратную совместимость; не делай широких рефакторингов без конкретного blocking bug.

**Доказательство:** небольшой тест/fixture каждого существующего слоя, реестр не поддерживаемых сценариев. Фраза «модуль существует» не заменяет работающий интеграционный тест.

### Итерация B. W01–W03, W12 — параметрические паспорта, SOAP, ресурсы и сервер

1. Введи явные паспорта `navigator_generic`, `navigator_sm_project`, `navigator_arka_project`, heritage/reference и synthetic families с полями источника и диапазона.
2. Проверь SOAP upstream tag/hash and native payload schema. Используй существующий `SoapAdapter / SoapSimulator`, тестируй stop/scan/slew/dump, epoch, quaternion и `prefix replay` по публичным контрактам (SOAP не snapshot-stateful).
3. Не выдумывай новый SOAP `get_temperature() / get_battery()`: модель тепла/электрики через отдельный resource ledger с уравнениями из физической спецификации; интегрируй с фактическими attitude/solar/exposure из SOAP, явно сохраняй расчетный provenance.
4. Проверь в действительном Podman CPU affinity/cgroup memory, `nvidia-smi`, PyTorch CUDA, доступность реальных SPICE/IERS kernels; сформируй `resource_receipt.json`. Если GPU недоступна — не притворяйся, что обучение GPU работает; issue + диагностический путь исправления host Podman/CDI.
5. Проверь аналитические тесты балансов энергии/тепла/памяти, импульсных разгрузок, точные единицы и зависимость от предшествующих действий.

**Доказательство:** одна малая SOAP probe с реальными stdout+telemetry и hash, one resource trace, один негативный и один позитивный test (только при действительном SOAP), на сервере — аппаратный receipt.

### Итерация C. W04–W07 — научные эксперименты P1–P5

1. Определи общие `ExperimentProtocol`, параметрические решения, hard/soft constraints, виды fidelity, валидатор и методы multiobjective search.
2. Подключи научные L4 evaluators для РСДБ imaging, Single Dish, EOP/Fisher+GLS, солнечных event windows/AoI и доставки уникальных данных группировкой. **Не подставляй произвольные «научные» баллы.**
3. Для каждого P1–P5 подготовь `small_fixture`, `benchmark_medium`, `research_batch_config` с каталогами, baseline, frozen hypothesis, random seeds и expected numerical invariants.
4. Прогони на сервере (после A/B) короткий конечный e2e, затем измеренные многократные исследования с независимым check. Ошибки solver/physics/science сохраняй.
5. Дай export `.csv/.json/.tex/.svg/.pdf` с точной привязкой к данному run и командой восстановления.

**Доказательство:** `analysis_report.json` для каждого P1–P5 с scientific estimate, deviation/baseline, uncertainty, verification state, compute resource usage; машинно проверяемый end-to-end тест.

### Итерация D. W08–W09 — научные данные, transformer и decision model (P6/P7)

1. Генерируй датасет **из реально проверенных** сценариев с состояниями, ресурсами, будущими исходами; отбрасывай/маркируй invalid, а не смешивай их с valid labels.
2. Подготовь split по разным исходным целям/условиям и отдельный OOD тест с другими диапазонами параметров и размерами задачи.
3. Обучи небольшой условный трансформер/warm-start сначала на обоснованном batch, только после этого масштабируй при реальном доступе к A100.
4. Реализуй воспроизводимую адаптацию подтверждённо доступной модели класса Decision Transformer, с явным происхождением, лицензией, форматом состояний/действий, сравнением `scratch/frozen/fine-tuned` там, где эти эксперименты корректны. Generic text LLM без compatible input не является готовой decision model.
5. **Каждый сгенерированный план** проходит существующий L2 checker и при необходимости L3 SOAP/L4 science, оценивай не similarity изображения, а legality, science, OOD, latency.

**Доказательство:** checkpoints hash, data manifest, learning curves, OOD, baseline comparisons, VRAM/runtime, корректная реакция на недоступный GPU.

### Итерация E. W10 — параметрический солнечный экран (P8)

1. Введи компактные проверяемые параметризации сетки полигонов и оптических характеристик; ограничения площади, материала, затенения, массы/объёма/упаковки — только подтверждённые или явно model parameters.
2. Используй векторное уравнение радиационного давления и момента из `02_PHYSICS_AND_SCIENCE_SPEC.md`, проверяй нормали, знаки и коэффициенты совместно с `input.cpp` SOAP.
3. Передавай mesh/polyгons через **реальную** native схему SOAP и оцени момент на одинаковых программах наблюдений; если SOAP не поддерживает нужное затенение, фиксируй model gap, не выдавай unsupported geometry за verified.
4. Оптимизируй форму на нескольких независимых программах, проверяй held-out program и интервалы отражения/положения центра масс; выводи Pareto момент/тепло/допустимость и сохраняй геометрию.

**Доказательство:** аналитические тесты пластины, SOAP roundtrip, baseline screen, model fidelity, retained candidate mesh. Результат — концептуальное проектное исследование, не сертификация изделия.

### Итерация F. W11 — UX/UI без разрастания кнопок

1. Сделай `docs/temporary/UI_AUDIT.md` по настоящему SPA/Web UI и текущим routes/action handlers, прежде чем редактировать.
2. Перегруппируй пользовательский опыт вокруг `Исследования → Эксперимент → Расчёты → Результаты`, используя общие компоненты крупных L1–L4 + training модулей. Главное действие и контекстные действия входят в понятные категории. Выполни обязательные уточнения части 3 §1.1: прямое календарное редактирование, минимум уникальных окон и измерение стандартных путей всех восьми сценариев.
3. Настройки задач и моделей — по прогрессивному раскрытию; не выводи слои MSB и SOAР jargon на основной экран.
4. Реализуй честные индикаторы `UNKNOWN`, source provenance, thermal/electric resource margins, live job status, drilldowns science, Гантт и сравнение.
5. Не ломай обратную совместимость. Выполняй P0→P1→P2→P3 по `03_UX_UI_SPEC.md`; браузерные тесты и keyboard navigation обязательны по доступным ресурсам.

**Доказательство:** common e2e user journey, failure/recovery and unknown states, API regression; если браузерную проверку выполнить нельзя — явно запиши ограничение.

### Итерация G. Регрессия, экспериментальная и научная приёмка

1. Составь `docs/temporary/goal/CURRENT.md` с таблицей W00–W12 и P1–P8, source evidence, fixtures, tests, actual receipts, missing scope.
2. Для каждого P запусти fixed seeds, appropriate baseline, independent scientific checks, sensitivity and repeated runs in stated compute budget.
3. Создай `docs/temporary/goal/CURRENT.md` с проверенными (!) exact CLI/API командой/порядком и путями данных, sha256 и `resource_receipt`.
4. Отдельно маркируй `experiment_executable`, `research_conclusion_supported`, `manuscript_ready`, `hardware_certified` (последний не утверждать самостоятельно).
5. Ошибки, невозможность native SOAP подтверждения, недоступные параметры или отрицательные исследовательские результаты **сохраняй как ограничения**, не подменяй успешными тестовыми фикстурами.

## Рабочий цикл агента

- **До каждой работы:** читай соответствующий W##, реальные исходники, контракт и тесты.
- **При каждом существенном изменении физики:** первичный источник → уравнение с единицами → контракты → аналитический test → реализация → проверка в SOAP/независимом оценивании → provenance.
- **При каждом изменении архитектуры:** объясни, почему нельзя переиспользовать уже существующий plugin или MSB operation. Без причины новый глобальный слой запрещён.
- **После каждой законченной итерации:** изменённые файлы, тестовая команда и фактический результат, новые научные данные/графики, remaining blockers и ресурсное потребление.
- **При незавершённости:** не обещай фоновое выполнение. Зафиксируй точное текущее состояние и следующий безопасный набор коммитов/вычислений.
- **Срок:** к 26.12.2026 собраны научные результаты, к 26.01.2027 подготовлены экспериментальные приложения к рукописям. Если физически нельзя доказать результат за данный срок, честно сообщи препятствие и количественную проверку, необходимую для устранения.

**Первое исполняемое действие:** создать ревизию W00 и матрицу P1–P8 до изменения кода. Не начинать с переработки веб-дизайна и не бросаться сразу обучать трансформер на сомнительных данных.
