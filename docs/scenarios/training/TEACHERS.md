# Учитель и происхождение учебных планов

[Обучение](README.md) · [Вход и адаптер прибора](INSTANCES.md) · [Episode](EPISODES.md)

`solve_teacher` выбирает учителя через установленный учебный адаптер прибора.
`collect_model_plans` использует тот же контракт для классического плана,
с которым сравниваются предложения policy. Выбор solver и его предметные
настройки находятся в `plugins/training`; новые методы MSB, сущности `domain`
или HTTP-маршруты для другого прибора не нужны.

Штатные `AntennaTrainingDomain` и `SpacecraftTrainingDomain` из
`input_adapters.py` выбирают GDS. Общий код стадий в `dataset.py` и
`aggregation.py` не создаёт GDS и не редактирует его конфигурацию.

## Запуск и область результата

```python
plans = planner.solve_teacher(instances, restarts=3, physical_checks=False)
```

Для каждого instance выполняются от 2 до 1000 последовательных запусков с
`seed = instance.seed + restart`. Сохраняются все результаты, включая
недопустимые планы. Одинаковый ответ разных запусков также сохраняется:
разные seeds сами по себе не гарантируют разнообразия решений.

`physical_checks=False` требует `label_scope="structural_only"`. При
`True` адаптер обязан включить предусмотренные его solver физические проверки
и вернуть `label_scope="physical"`. Этот флаг описывает режим поиска;
результат учителя не подменяет полный rollout и научную оценку. Дорогие labels
создаются отдельными стадиями `simulate_training` и `run_science_generator`
с выбранными L3/L4; см. [сохранённую границу](EVALUATION.md).

У штатного GDS первый запуск имеет `generator_id="GDS"`, остальные —
`GDS_RANDOM_RESTART`. Seed из `scenario.config.gds` удаляется только из
рабочей копии, чтобы не перекрывать seed конкретного restart. Сохранённый
исходный instance не меняется. В aggregation запрашивается структурный режим.

## Контракт адаптера

Кроме методов входа/graph/action, адаптер реализует:

```python
def teacher(self, planner, intent, *, restart, physical_checks):
    from mission_planner.plugins.training.teachers import PreparedTeacher

    # Метод получает принадлежащую ему копию с уже выбранным seed.
    engine = planner.registry.get("scheduler", "my_reference_solver")
    # Этот пример допускает только структурный solver. Для physical_checks=True
    # нужен исполнитель, действительно поддерживающий такой режим.
    if physical_checks:
        raise ValueError("Этот учитель поддерживает только структурный режим")
    return PreparedTeacher(
        intent=intent,
        engine=engine,
        generator_id="REFERENCE_SOLVER",
        parameters={"restart": restart, "physical_checks": False},
        label_scope="structural_only",
    )

def check_plan(self, planner, schedule):
    return self.structural_checker(schedule)

perturbation_generator_id = "REFERENCE_SOLVER"
```

`teacher` подготавливает вызов, но не запускает поиск. Он может выбрать
алгоритм, бюджет и другие поисковые параметры, сохранив seed и физическую
задачу. `engine` предоставляет `plan(intent)` и `EngineSpec` роли `scheduler`,
версии контракта `1.0`, с поддержкой данного scenario ID. Результат `plan`
должен быть `ScheduleCandidate` того же прибора.

`check_plan` применяется при чтении плана и после локального изменения или
предложения policy. Он возвращает структурно проверенный `ScheduleCandidate`
того же прибора; сохранённая строка `status` не является подтверждением.
Предметные правила реализуются в соответствующем плагине уровня L2.

`generator_id` и `perturbation_generator_id` выбираются из классов источников
§6 Training: `GDS`, `GDS_RANDOM_RESTART`, `GDS_PERTURBED`, `RANDOMIZED_GREEDY`,
`BEAM_SEARCH`, `NEURAL_POLICY`, `NEURAL_POLICY_GDS_REPAIR`, `MANUAL_PLAN`,
`REFERENCE_SOLVER`. Это классификация происхождения, а не перечень девяти
поставляемых алгоритмов. Конкретную реализацию определяет паспорт движка.
Штатный адаптер обозначает локальные изменения как `GDS_PERTURBED`;
сторонний адаптер не получает эту метку автоматически. Предложения текущей
policy имеют `NEURAL_POLICY` и hash весов модели.

## Паспорт, кэш и изменённые планы

До поиска сохраняется независимая копия паспорта `teacher_provenance`:

- класс источника, seed, номер restart и `label_scope`;
- полный `EngineSpec`, включая версию и hash реализации;
- фактические параметры, объявленные адаптером;
- версия, hashes реализации и `provenance_inputs()` учебного адаптера;
- дополнительные `provenance_inputs()` движка, если метод предоставлен.

Паспорт должен быть конечным JSON. В `parameters` адаптер должен включать все
эффективные настройки своего учителя; файл конфигурации или внешние данные
фиксируются дополнительными provenance inputs. Подготовка вызывается и при
повторе, чтобы получить текущую идентичность учителя без запуска поиска.

Ключ кэша включает ID и SHA-256 исходного instance, подготовленный intent,
полный паспорт учителя и software manifest. Изменение реализации, версии,
параметров, дополнительных входов или файла instance требует нового вызова.
Совпадение ключа повторно использует завершённый результат данного run.
Неправильный тип результата или другой scenario ID отклоняются до публикации
плана и записи checkpoint.

Локальные `move/drop/swap` сохраняют исходные планы и происхождение родителя,
добавляют `parent_plan_id` и параметры `perturbation`. После изменения действий
план получает только структурную оценку: ссылка `evaluation_ref` прежних
действий не наследуется. Новые физические labels нужно получить отдельно.

## Проверки и границы

`TEACHER_CONFIG_INVALID` сообщает о неправильных seeds/restarts или неявном
boolean `physical_checks`. `TEACHER_CONTRACT_INVALID` означает нарушение
контракта адаптера, несовместимый паспорт или неправильный результат.

`tests/training/test_training_teacher_contract.py` использует вымышленный прибор,
готовые действия и подставные предложения policy. Проверяются MSB-вызов,
передача режима/параметров, сохранение всех restarts, повтор и инвалидирование
кэша, ошибки до solver/публикации и удаление устаревших labels. Настоящие solver,
нейросеть, обучение и L3/L4 этими тестами не запускаются.

Контракт охватывает подготовку входов, учителя, структурного checker и
сохранение планов. Полная переносимость остальных стадий на другой прибор
ещё требует обобщения штатных зависимостей в inference/benchmark.
L3/L4 выбираются из плагинов проекта и связаны сохранённым исполнением;
их физическая корректность требует отдельной приёмки. Это отмечено в [аудите](../../audit/REQUIREMENTS_AUDIT.md).

## Квоты источников и закрепление версий

`config.selection.sampling_mix` ограничивает состав episodes и выбор L3
отдельно для каждого источника. `config.generation.version_policy`
задаёт запись происхождения либо строгие pins adapter/engines;
политика наследуется последующими учебными стадиями. При pinned новая
версия не принимается автоматически и несовпадение запрещает cache hit.
Формат, сохранение через GUI и точные границы — в
[настройках учебного эксперимента](CONFIGURATION.md).
