"""Общие операции L1–L4 и иерархии; сценарные события описаны отдельно.

Это объяснения принятых параметров, не новые validators или физические модели.
Пустой путь описывает саму операцию, в том числе операцию без аргументов.
"""

from planner.domain.data.documentation import section


VARIABLES = {
    "kind": ("preferred_start — старт цели; block_start — перенос целого защищённого блока; duration — длительность; config — числовой вход scenario.config; decision — существующее решение; source_choice/station_subset_choice — выбор antennaarray; roll — смещение крена свободных целей spacecraft/SVLBI, в радианах.", None),
    "placement_id": ("Для block_start — ID BlockPlacement в intent.blocks. Внутренние времена/параметры сохраняются; начало округляется к сетке внутри bounds, а окна и envelope проверяются отдельно.", None),
    "goal_id": ("ID цели для изменения времени, длительности, источника, состава станций или roll. Для roll задайте этот ключ либо goal_ids.", None),
    "goal_ids": ("Только roll: разные ID целей с одним смещением в радианах относительно исходных контрактов. Service связанной SVLBI калибровки включается автоматически. Protected/past цели менять нельзя.", None),
    "path": ("Список существующих ключей/индексов внутри scenario.config для config либо intent.decisions для decision. Новые ключи не создаются.", None),
    "type": ("float по умолчанию; int округляет предложение до целого. Дискретные choices требуют целочисленных индексов.", None),
    "bounds": ("Конечные возрастающие [нижняя, верхняя] границы. Для времени — секунды; для roll — радианы; для входа — его физическая единица; для choices — индексы.", "единица переменной"),
    "choices": ("Явные source_id либо списки station_id, индексируемые переменной выбора. Применяется только к антенной сети.", None),
}

WINDOW = {
    "window_s": ("Границы [начало, конец] локального изменения в секундах от эпохи сценария. Прошлое и защищённые действия сохраняются.", "s"),
    "goal_ids": ("ID целей, разрешённых к пересчёту внутри окна. Остальные действия служат фиксированным контекстом; правила пар и блоков сохраняются.", None),
}


def op(name, fields, *, guide="experiment/README.md", layer="L1–L4", scenarios=(), prefix=""):
    """Единый формат metadata для фактического имени зарегистрированной MSB операции."""
    return section(owner="operation:" + name, prefix=prefix, scenarios=scenarios, layer=layer, guide=guide, fields=fields)


def entries():
    """Общие действия с версиями/расписанием и варианты внешнего поиска."""
    rows = []
    rows += op("constraint_coverage", {
        "": ("Прочитать полноту правил и сохранённые свидетельства проверки выбранного снимка. Не запускает модели и не изменяет проект.", None),
        "object_name": ("Имя ScenarioSnapshot, ExperimentIntent, ScheduleCandidate, TwinRunResult или PlanEvaluation. Без него показывается только библиотека правил и процедур.", None),
        "offset": ("Смещение страницы внутри каждой категории отчёта; неотрицательное целое.", "записи"),
        "page_size": ("Размер страницы каждой категории, целое от 1 до 200; счётчики содержат полные количества.", "записи"),
    }, layer="L2/L3", guide="L2_scheduler/README.md")
    summaries = {
        "prepare": "Подготовить программу наблюдений из состава мира и подключённых моделей.",
        "snapshot": "Сохранить отдельный снимок сценария из аргумента scenario.",
        "configure": "Сохранить настройки в отдельном именованном объекте разрешённого типа.",
        "schedule": "Составить расписание выбранным планировщиком L2.",
        "check": "Повторно проверить расписание, включая физическое состояние после изменений и защищённые блоки.",
        "edit": "Изменить выбранные действия и получить новый DRAFT. Старое подтверждение допустимости аннулируется.",
        "repair": "Исправить расписание по результатам проверки. Можно ограничить время и набор целей.",
        "simulate": "Исполнить проверенное расписание выбранным L3 цифровым двойником.",
        "synthesize": "Получить синтетические наблюдения L4 по исполнению L3; неуспешные участки не становятся научной экспозицией.",
        "infer": "Аргументы не требуются: оценить научные данные выбранным сценарием L4.",
        "evaluate": "Выполнить L2, L3, ограниченные попытки repair и L4, затем получить отдельные заявленные цели L1.",
        "optimize": "Выбрать режим L1, переменные и бюджет поиска либо явные конфигурации для sensitivity.",
        "assess": "Оценить неопределённость и отказы выбранного плана по configuration и необязательной fidelity_policy.",
        "generate_training_instances": "Аргументы не требуются: входы берутся из config.generation выбранного ScenarioGeneratorConfig.",
        "dataset": "Аргументы не требуются: выполнить этапы подготовки датасета из config выбранного ScenarioGeneratorConfig.",
        "register_model": "Зарегистрировать выбранный TrainingRun после успешного benchmark. Укажите benchmark или benchmarks. Статус EXPERIMENTAL не включает модель в production.",
        "refine_mission": "Аргументы не требуются: уточнить следующее окно MissionAllocation/MissionProgress с сохранением подтверждённого прошлого.",
    }
    for name, description in summaries.items():
        rows += op(name, {"": (description, None)})
    rows += op("snapshot", {"scenario": ("JSON объекта ScenarioSnapshot: сценарий, эпоха, горизонт, сетка, EngineProfile и физическая конфигурация.", None)})
    rows += op("configure", {
        "entity": ("Объект JSON с полями type и name. Выберите тип из configuration_types. Для нового объекта укажите свободное имя.", None),
        "input_form": ("Имя формы из input_forms. Перед сохранением APS проверит структуру и значения полей по правилам формы.", None),
        "workflow_revision": ("Укажите true, чтобы сохранить правку существующей схемы вычислений под тем же именем в новом снимке проекта.", None),
    })
    rows += op("instantiate_routine", {
        "": ("Добавить цель из сохранённой процедуры в новый снимок ExperimentIntent. Проверяет схему и установленный сценарный обработчик; не моделирует исполнение.", None),
        "routine_name": ("Имя процедуры в библиотеке проекта. Новый снимок содержит выбранное определение.", None),
        "goal_name": ("Новое уникальное имя создаваемой научной или служебной цели.", None),
        "target_id": ("Источник/цель наведения из каталога выбранного сценария.", None),
        "parameters": ("Параметры вызова по parameters_schema процедуры и контракту compiler_id.", None),
        "parameters.duration_s": ("Номинальная длительность встроенной процедуры в SI-секундах; фактическую возможность проверяет L3.", "s"),
        "parameters.action_parameters": ("Физические параметры действия по контракту сценарного L3/L4. Верхние ключи заменяют defaults effects.action_parameters.", None),
        "parameters.resources": ("Эксклюзивные ресурсы действия; заменяют defaults effects.resources.", None),
        "windows": ("Список TimeWindow для полного размещения процедуры внутри горизонта.", None),
        "priority": ("Неотрицательный приоритет новой цели, по умолчанию 1. Не является научной метрикой.", "1"),
        "optional": ("Разрешено ли пропустить цель при поиске. По умолчанию false.", None),
    }, layer="L2/L3/L4", guide="L2_scheduler/README.md")
    rows += op("check", {"revalidate_block_configuration": ("Разрешить повторную проверку сохранённых блоков в новой конфигурации. Не переносит старый физический сертификат автоматически; по умолчанию false.", None)}, layer="L2/L3", guide="L2_scheduler/README.md")
    rows += op("edit", {"changes": ("Список action_id/patch. Locked действия и уже начатое прошлое менять нельзя.", None)}, layer="L2", guide="experiment/RESULTS.md")
    rows += op("edit", {"action_id": ("Имя существующего действия, а не его goal_id.", None), "patch": ("Новые значения start_s, duration_s, target_id, resources, parameters или kind. Остальные поля запрещены.", None)}, prefix="changes.*", layer="L2", guide="experiment/RESULTS.md")
    rows += op("edit", {
        "start_s": ("Новое начало действия от эпохи; не может уходить в защищённое прошлое.", "s"),
        "duration_s": ("Новая длительность действия; допустимость сетки и исполнения требует check/repair.", "s"),
        "target_id": ("ID новой цели наведения из каталога данного сценария.", None),
        "resources": ("Новый список занятых ресурсов; совместимость и конфликты проверяет L2.", None),
        "parameters": ("Новый словарь параметров действия по контракту его сценария. Словарь заменяется целиком, не сливается по вложенным ключам.", None),
        "kind": ("Новый тип действия по контракту сценария; переименование не отменяет физические ограничения.", None),
    }, prefix="changes.*.patch", layer="L2", guide="experiment/RESULTS.md")
    for name in ("schedule", "repair"):
        rows += op(name, {"solver_method": (
            "Выберите алгоритм для этого расчёта. В автоматическом режиме действует настройка планировщика.",
            None)}, layer="L2", guide="L2_scheduler/optimization/gds.md")
    rows += op("repair", WINDOW | {
        "feedback": ("Передайте замечания L3. Без них APS использует сохранённые измерения для того же расписания. Если расписание изменилось, APS учитывает текущие нарушения.", None),
        "quantum_s": ("Отдельный шаг локального окна; нужен window_s и capability local_quantum выбранного scheduler.", "s"),
    }, layer="L2/L3", guide="L2_scheduler/README.md")
    for name in ("simulate", "synthesize"):
        rows += op(name, {"seed": ("Начальное число для случайных выборок. По умолчанию используется значение из сценария. Для повтора используйте те же входы и условия расчёта.", None)}, layer="L3/L4")
    for name in ('check','simulate'):
        rows += op(name, {'inputs': ('Имя объекта проекта для каждого дополнительного входа модели. После проверки моделирование использует эти данные. После замены данных повторите проверку.', None)},
                   layer='L3', guide='L3_simulator/external.md')
    rows += op("evaluate", {"repair_limit": ("Максимум повторных исправлений после неуспешного L3, от 0 до 100; по умолчанию 3. Начальная попытка исполнения не входит в этот лимит.", "исправления")})
    rows += op("optimize", {
        "mode": ("pareto — поиск по config.objectives; extrema — отдельная оптимизация каждой цели; single — запуск по текущему списку целей без разложения на extrema; sensitivity — оценки заданных конфигураций и локальная OLS.", None),
        "variables": ("Непустой список переменных DecisionCodec для режимов поиска. Вектор целей определяется config.objectives сценария.", None),
        "generations": ("Положительное число поколений; по умолчанию 10. Для продолжения не может быть меньше уже сохранённого числа.", "поколения"),
        "population": ("Размер популяции, не менее 4; по умолчанию 24. Менять при продолжении прежнего checkpoint нельзя.", "кандидаты"),
        "configurations": ("Список явных наборов изменений и регрессоров для sensitivity. Корреляция/OLS не подтверждает причинный закон.", None),
    }, layer="L1", guide="architecture/README.md")
    rows += op("optimize", VARIABLES, prefix="variables.*", layer="L1", guide="architecture/README.md")
    rows += op("optimize", {
        "changes": ("Изменения существующих числовых полей scenario.config для данного варианта.", None),
        "changes.*.path": ("Список ключей/индексов относительно scenario.config.", None),
        "changes.*.value": ("Новое значение в единицах соответствующего физического параметра.", "единица параметра"),
        "regressors": ("Числовой вектор объясняющих переменных в одинаковом порядке для всех вариантов; свободный член OLS добавляет отдельно.", "единицы регрессоров"),
    }, prefix="configurations.*", layer="L1", guide="architecture/README.md")
    rows += hierarchy_entries()
    return rows


def hierarchy_entries():
    """Общие операции блоков во всех трёх сценариях, без модели ресурса КА."""
    rows = []
    rows += op('prepare_optimization', {
        '': ('Создать ExperimentIntent из выбранного расписания с его целями, блоками и locked действиями, без старой телеметрии. Затем задайте variables и запустите оптимизацию.', None),
        'name': ('Имя новой задачи; исходное расписание сохраняется.', None),
        'seed': ('Необязательный seed нового поиска; по умолчанию seed сценария.', None),
    }, guide='L1_optimizer/README.md', layer='L1/L2')
    scope = dict(guide="L2_scheduler/README.md", layer="L1/L2")
    rows += op("freeze", {
        "": ("Сохранить выбранные проверенные действия как блок с явным контрактом применения.", None),
        "action_ids": ("ID действий текущего расписания, включаемых в блок.", None),
        "name": ("Имя нового сохранённого блока.", None),
        "contract": ("BlockContract с hash проверенной конфигурации, envelopes состояния и допустимыми окнами старта.", None),
    }, **scope)
    for name, title in (("reference_block", "Создать ссылку на сохранённый блок"), ("fork_block", "Создать редактируемую ветвь блока"),
                        ("edit_block", "Изменить разрешённые поля блока"), ("expand_block", "Раскрыть разрешённый macro")):
        rows += op(name, {"": (title + ". Исходный объект сохраняется.", None), "name": ("Имя нового объекта. Можно оставить имя по умолчанию.", None)}, **scope)
    rows += op("fork_block", {
        "mode": ("FREE, PARAMETERIZED или EXPANDABLE; по умолчанию FREE. У новой ветви нет прежнего контракта физической проверки.", None),
        "allowed_parameters": ("Для PARAMETERIZED: явные пути редактируемых полей через /, со стабильными ID действий и дочерних узлов.", None),
        "parameter_bounds": ("Разрешённая область для каждого пути: enum либо minimum/maximum. Путь должен быть разрешён в allowed_parameters.", None),
        "parameter_bounds.*.enum": ("Явный список допустимых значений параметра.", None),
        "parameter_bounds.*.minimum": ("Включённая нижняя граница числового параметра.", "единица параметра"),
        "parameter_bounds.*.maximum": ("Включённая верхняя граница числового параметра.", "единица параметра"),
    }, **scope)
    rows += op("edit_block", {
        "changes": ("Список path/value. Режим узла, защищённые потомки и области параметров ограничивают правку.", None),
        "changes.*.path": ("Путь к полю блока через /. Доступны actions, children, bounds, constraints, offset_s и goals.", None),
        "changes.*.value": ("Новое значение разрешённого поля; единицы и допустимая область принадлежат этому полю.", None),
    }, **scope)
    shared = {"start_s": ("Абсолютный старт размещённого блока в секундах от эпохи сценария, вне защищённого прошлого.", "s"),
              "state": ("Именованные значения начального состояния для проверки pre_state_envelope. Это проверка условия вставки, не замена L3.", None),
              "state.*": ("Начальное значение данной переменной в единицах соответствующего envelope ресурса/состояния.", "единица состояния"),
              "placement_id": ("ID размещения блока внутри расписания, отличный от имени его шаблона.", None)}
    rows += op("insert_block", shared | {
        "": ("Вставить сохранённый блок с проверкой границ и условий. Затем проверьте полученное расписание.", None),
        "block_name": ("Имя существующего PlanNode в текущем проекте.", None),
        "goal_mapping": ("Соответствие ID целей шаблона целям расписания; связи внутри блока переносятся вместе.", None),
        "goal_mapping.*": ("ID целевой цели для данного исходного goal_id блока.", None),
        "recheck": ("Разрешить вставку редактируемого блока без старого контракта для новой проверки. Не разрешает обход frozen/reference контракта.", None),
    }, **scope)
    rows += op("move_block", shared | {"": ("Сдвинуть указанное размещение целиком, сохраняя внутренние относительные времена и ограничения блока.", None)}, **scope)
    rows += op("advance_horizon", {"": ("Зафиксировать начавшуюся часть расписания для последующего причинного repair.", None),
        "past_until_s": ("Новая граница прошлого от эпохи; уже начавшееся действие сохраняется целиком, даже если оно ещё не закончилось.", "s")}, **scope)
    return rows


def argument_aliases(entries):
    """Переиспользовать описание действия в patch и SD контракта во входе события."""
    rows = []
    for row in entries:
        if row["owner"] == "Action" and row["path"][:1] == ["parameters"]:
            rows.append({**row, "owner": "operation:edit", "path": ["changes", "*", "patch", *row["path"]]})
        prefix = ["config", "calibration", "contracts", "*"]
        if (row["owner"] == "ScenarioSnapshot" and row["scenarios"] == ["spacecraft"]
                and row["path"][:4] == prefix):
            tail = row["path"][4:]
            if tail and tail[0] not in {"required_exposure_s", "windows_s", "partial_science_allowed"}:
                rows.append({**row, "owner": "operation:add_target_of_opportunity",
                             "path": ["event", "target", "contract", *tail], "guide": "L2_scheduler/spacecraft/observations.md"})
        if (row["owner"] == "ObservationGoal" and row["scenarios"] == ["spacecraft"]
                and row["path"][:2] == ["parameters", "calibration_request"]):
            rows.append({**row, "owner": "operation:add_target_of_opportunity",
                         "path": ["event", "target", "contract", *row["path"][1:]], "guide": "L2_scheduler/spacecraft/observations.md"})
    return rows
