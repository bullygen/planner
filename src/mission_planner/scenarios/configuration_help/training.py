"""Обучение L1/L2: параметры датасета и train; без импорта PyTorch."""

from mission_planner.domain.configuration_help import section


def entries():
    """UI metadata повторяет смысл входов dataset/learning, а не их валидацию."""
    data = dict(owner="ScenarioGeneratorConfig", layer="Обучение L1/L2", guide="L5_training/README.md")
    rows = [
        *section(**data, prefix="config", fields={
            "generation": ("Семейства входных задач и предел их числа; каждое семейство принадлежит одному split.", None),
            "teacher": ("Повторные поиски выбранного учителя для получения расписаний.", None),
            "perturbations": ("Локальные изменения учительских планов для положительных и отрицательных примеров.", None),
            "selection": ("Явный бюджет планов, которым будут рассчитаны физические labels.", None),
            "simulation": ("Выполнение выбранных планов в L3 с сохранением результата и телеметрии.", None),
            "science": ("Научная оценка L4 из сохранённых исполнений L3.", None),
            "dataset": ("Построение episodes, индексов prefix и пар для ranking из сохранённых результатов.", None),
        }),
        *section(**data, prefix="config.generation", fields={
            "max_instances": ("Положительный целый предел общего числа задач. Сумма families.instances проверяется до генерации; ориентир 200000 не является скрытым ограничением.", "задачи"),
            "families": ("Непересекающиеся семейства задач; физические дубликаты между splits отвергаются.", None),
            "version_policy": ("Политика версий передаётся из instances в teacher, L3/L4 и dataset. record записывает происхождение; pinned запрещает отсутствующие или несовпадающие паспорта до вызова и кэша. Не обновляет зависимости.", None),
            "version_policy.mode": ("record (по умолчанию) либо pinned. Закрепление разрешается только явной настройкой пользователя; новая версия автоматически не принимается.", None),
            "version_policy.adapters": ("pinned: SHA-256 полного паспорта training adapter по ID сценария. Можно закрепить несколько установленных сценариев.", None),
            "version_policy.adapters.*": ("64 строчных hex символа: digest(passport(adapter)). Включает код, объявленную версию и внешние входы адаптера.", None),
            "version_policy.engines": ("pinned: словари scheduler, twin, observation, science. В каждом — plugin_id и SHA-256 фактического паспорта. Отсутствующий используемый исполнитель запрещён.", None),
            "version_policy.engines.*.*": ("SHA-256 passport(engine) без scenario_inputs. Закрепляет код, spec и provenance_inputs; физические входы каждого instance записываются отдельно.", None),
            "version_policy.software_sha256": ("Необязательно: SHA-256 всего software_manifest дополнительно запрещает изменение сборки, lock, Python, пакетов, registry и внешних входов. При переносе в другое окружение может потребоваться явно создать новую конфигурацию.", None),
        }),
        *section(**data, prefix="config.generation.families.*", fields={
            "family_id": ("Уникальный идентификатор семейства; единица независимости при оценке benchmark.", None),
            "split": ("train, validation, test или ood_test. Нормировки строятся только по train.", None),
            "instances": ("Положительное целое число задач в этом семействе; дроби и boolean запрещены.", "задачи"),
            "seed": ("Неотрицательный целый seed генерации параметров и seeds отдельных задач семейства.", None),
            "scenario": ("ID примера из установленного плагина; штатные примеры — antennaarray, spacecraft, svlbi. Другой прибор добавляет свою фабрику или задаёт intent.", None),
            "options": ("Именованные аргументы учебного генератора выбранного сценария; для собственных входов используйте intent.", None),
            "intent": ("Полный ExperimentIntent вместо учебного генератора. Сохраняется как immutable вход задачи.", None),
            "objective_names": ("Подмножество имён objectives исходного intent; неизвестные и повторяющиеся имена запрещены.", None),
            "parameters": ("Явные проектные диапазоны конфигурации или аргументов фабрики. Это план выборки задач, не модель физической неопределённости.", None),
            "parameters.*.target": ("config (по умолчанию): поле scenario.config после создания задачи; options: аргумент фабрики до создания, например число целей N. options недопустим с готовым intent.", None),
            "parameters.*.distribution": ("uniform (по умолчанию): равномерное вещественное число; uniform_integer: равномерное целое, обе границы включены. Целочисленные границы должны помещаться в signed int64.", None),
            "parameters.*.path": ("Непустой список ключей словаря/неотрицательных индексов списка, выбирающий существующее конечное числовое поле target. Повторяющиеся и перекрывающиеся пути запрещены; произвольный код не выполняется.", None),
            "parameters.*.bounds": ("Нижняя и верхняя границы в единицах выбранного параметра; для uniform_integer только целые JSON числа, для uniform — конечный вещественный диапазон. При равных границах значение фиксировано.", "единица выбранного параметра"),
        }),
        *section(**data, prefix="config.teacher", fields={
            "restarts": ("Число независимых учительских запусков с разными seeds на задачу, от 2 до 1000; отдельно от native GDS restarts.", "запуски"),
            "physical_checks": ("Включить физические проверки во время учительского поиска; иначе первоначальные labels только структурные.", None),
        }),
        *section(**data, prefix="config.perturbations", fields={
            "per_plan": ("Число создаваемых локальных возмущений одного учительского плана, от 0 до 100.", "варианты"),
            "seed": ("Seed move/drop/swap возмущений; locked и исполненные действия сохраняются.", None),
            "move_slots": ("Положительный диапазон перемещения в слотах сетки сценария.", "слоты"),
        }),
        *section(**data, prefix="config.selection", fields={
            "max_rollouts": ("Неотрицательная целая квота выбранных номинальных планов. Вложенные robustness/repair исполнения и native preflight считаются отдельно.", "планы"),
            "per_instance": ("Неотрицательный общий предел L3 на задачу/генератор; действует дополнительно к sampling_mix и max_rollouts.", "исполнения"),
            "sampling_mix": ("Необязательные квоты по generator_id: GDS, GDS_RANDOM_RESTART, GDS_PERTURBED, RANDOMIZED_GREEDY, BEAM_SEARCH, NEURAL_POLICY, NEURAL_POLICY_GDS_REPAIR, MANUAL_PLAN, REFERENCE_SOLVER. Пропущенный источник исключается; без mix все планы входят в dataset. Порядок исходного индекса сохраняется.", None),
            "sampling_mix.*.dataset": ("Неотрицательный целый предел episodes данного источника на один instance. Отбор до L3 не зависит от успеха или неудачи симуляции; это квота, не вес loss и не вероятность.", "планы/задача"),
            "sampling_mix.*.simulation": ("Неотрицательная квота L3 из выбранных episodes, не больше dataset. Дополнительно ограничивается per_instance и общим max_rollouts. Недостающие планы не дублируются.", "исполнения/задача"),
        }),
        *section(**data, prefix="config.simulation", fields={
            "workers": ("Число параллельных rollout workers, от 1 до 32; все используют общий бюджет задания.", "workers"),
            "diagnostic_every": ("Период сохранения расширенных диагностических результатов; 0 отключает периодическую диагностику.", "исполнения"),
        }),
        *section(**data, prefix="config.science", fields={
            "enabled": ("Рассчитать L4 по исполненным действиям L3; частичный отказ сохраняет доступные наблюдения.", None),
            "workers": ("Число параллельных workers L4, от 1 до 32; общий бюджет задания сохраняется.", "workers"),
        }),
        *section(**data, prefix="config.dataset", fields={
            "max_pairs_per_instance": ("Верхняя граница числа ranking пар на задачу; сами планы не копируются в каждую пару.", "пары"),
        }),
    ]
    rows += section(owner='operation:train', prefix='', layer='L5',
        guide='L5_training/external.md', fields={
            'module': ('Для внешнего L5 на ExperimentIntent: имя установленного обучающего модуля. Без явного имени используется scenario.config.training_module; путь импорта в JSON не передаётся.', None),
            'parameters': ('Параметры внешнего L5 по схеме выбранного модуля. Дополняют и заменяют соответствующие значения scenario.config.module_parameters для этого модуля.', None),
            'resume': ('Для внешнего L5: boolean, по умолчанию false. true продолжает сохранённое обучение с теми же входами, параметрами и реализацией; отсутствие подходящего сохранения вызывает отказ.', None),
        })
    # Эти шаги dataset pipeline доступны и как самостоятельные MSB операции.
    # Аргументы передаются прямо в операцию, без префикса config.<раздел>.
    operation_sections = {"teacher": "solve_teacher", "perturbations": "perturb_plans",
                          "selection": "select_simulation_batch", "simulation": "simulate_training",
                          "science": "run_science_generator", "dataset": "build_dataset"}
    rows += [{**row, "owner": "operation:" + operation_sections[row["path"][1]], "path": row["path"][2:]}
             for row in rows if len(row["path"]) > 2 and row["path"][1] in operation_sections]
    rows += [{**row, 'owner': owner, 'path': ['configuration', *row['path'][2:]]}
             for row in rows if row['path'][:3] == ['config', 'generation', 'version_policy']
             for owner in ('TrainingInstances', 'TeacherPlans')]
    # Одна декларация для аргумента операции и сохранённого TrainingRun.
    for owner, prefix in (("operation:train", "configuration"), ("TrainingRun", "config")):
        context = dict(owner=owner, layer="Обучение L1/L2", guide="L5_training/README.md")
        rows += section(**context, prefix=prefix, fields={
            "seed": ("Seed инициализации весов и воспроизводимых выборок обучения.", None),
            "stages": ("Последовательные стадии: gds_imitation_pretrain, simulator_value_training, pairwise_ranking.", None),
            "stages.*.name": ("Стадия: сумма policy NLL, затем сумма доступных BCE/MSE, затем Pareto ranking. Допускается последовательный префикс объявленного порядка; отсутствие метки не меняет вес других выходов.", None),
            "stages.*.epochs": ("Целое число эпох данной стадии, от 1 до 10000; строки, дробные числа и boolean отклоняются. Продолжение восстанавливает последнюю подтверждённую эпоху.", "эпохи"),
            "architecture": ("Размеры sparse graph transformer и его выходных голов; ограничиваются до выделения весов.", None),
            "device": ("cpu или cuda. CUDA разрешается только при фактической доступности устройства.", None),
            "cpu_threads": ("Положительное число потоков Torch CPU, не более 256; ограничение CPU задания действует дополнительно.", "потоки"),
            "max_parameters": ("Предельное число обучаемых параметров; проверяется на meta модели до выделения весов и optimizer state.", "параметры"),
            "max_training_steps": ("Максимум записей с доступным loss на эпоху: episodes или ranking pairs. Это число примеров, не обновлений optimizer; пустые labels пропускаются.", "записи/эпоха"),
            "max_validation_steps": ("Максимум validation записей с доступным loss на эпоху при выборе checkpoint; optimizer не вызывается.", "записи/эпоха"),
            "shuffle_buffer": ("Число записей в ограниченном буфере перемешивания, от 1 до 100000; dataset целиком не загружается.", "записи"),
            "learning_rate": ("Положительная скорость обучения выбранного optimizer.", None),
            "weight_decay": ("Неотрицательная регуляризация: отдельное затухание весов в AdamW, добавка L2 к градиенту в SGD. Одинаковое число имеет разные алгоритмические последствия.", None),
            "gradient_clip_norm": ("Положительный предел нормы градиента при отсечении перед optimizer step.", None),
            "continuous_loss_weight": ("Неотрицательный вес дополнительного loss непрерывного начала действия; 0 отключает этот loss.", None),
            "batch_size": ("Положительное число episodes или ranking pairs на одно обновление. Gradients накапливаются по одной записи; последний неполный пакет усредняется по фактическому числу записей. Увеличение не хранит все graphs, но меняет частоту обновлений.", "записи/обновление"),
            "optimizer": ("Алгоритм PyTorch и его параметры; defaults сохраняются в TrainingRun и определяют отдельный checkpoint.", None),
            "optimizer.name": ("adamw или sgd. Алгоритмы предоставляет PyTorch; произвольный импорт из JSON запрещён.", None),
            "optimizer.betas": ("AdamW: два коэффициента экспоненциального среднего градиента и его квадрата, каждый в [0,1).", "1"),
            "optimizer.eps": ("AdamW: положительная добавка в знаменатель для численной устойчивости.", None),
            "optimizer.amsgrad": ("AdamW: использовать максимум прошлых оценок второго момента AMSGrad; boolean.", None),
            "optimizer.foreach": ("Использовать операции над списками tensors; могут требовать дополнительную память размером порядка параметров. По умолчанию false.", None),
            "optimizer.momentum": ("SGD: неотрицательный коэффициент накопления прошлых градиентов; 0 отключает momentum.", "1"),
            "optimizer.dampening": ("SGD: неотрицательное ослабление нового градиента в momentum buffer.", "1"),
            "optimizer.nesterov": ("SGD: momentum Нестерова; требует momentum > 0 и dampening = 0.", None),
            "loss_weights": ("Коэффициенты ошибок обучения, не веса научного reward. Неизвестные heads запрещены; неуказанные веса равны 1, нулевые отключают соответствующий loss.", None),
            "loss_weights.policy": ("Неотрицательный вес суммы imitation NLL. При 0 policy не получает факт обучения и не допускается к декодированию.", "1"),
            "loss_weights.outcome": ("Словарь весов BCE/MSE по именам выходов; один коэффициент применяется отдельно к L1 и L2.", None),
            "loss_weights.outcome.*": ("Неотрицательный вес p_structural_feasible, p_simulation_success либо выбранной regression head. При 0 выход исключается из loss и счётчика использованных labels этой стадии.", "1"),
            "loss_weights.ranking": ("Словарь весов ranking по именам выбранных regression heads; сравниваются только явно заданные objectives пары.", None),
            "loss_weights.ranking.*": ("Неотрицательный вес pairwise loss отдельной цели для L1 и L2. Направление min/max берётся из данных; 0 отключает компоненту.", "1"),
            "deterministic": ("Запрашивать детерминированные алгоритмы Torch; неподдерживаемая операция может завершиться ошибкой.", None),
            "regression_heads": ("Уникальные имена метрик с train labels и нормировками. Источник и fidelity показаны в head_label_sources датасета и модели; выход без использованных при обучении labels не публикуется.", None),
            "episode_budget": ("Пределы одного графа/эпизода перед подготовкой tensor; превышение отклоняется, а не обрезает данные молча.", None),
            "episode_budget.max_nodes": ("Максимальное число узлов в одном графе.", "узлы"),
            "episode_budget.max_edges": ("Максимальное число рёбер разреженного графа.", "рёбра"),
            "episode_budget.max_policy_cells": ("Максимальное произведение длины последовательности на число действий с EOS.", "ячейки"),
        })
        rows += section(**context, prefix=prefix + ".architecture", fields={
            "hidden_size": ("Размер скрытого представления, от 32 до 512; должен делиться на attention_heads.", "компоненты"),
            "layers": ("Число sparse attention слоёв, от 1 до 12.", "слои"),
            "attention_heads": ("Число голов внимания, от 1 до 16; hidden_size должен делиться на это число.", "головы"),
            "feedforward_size": ("Внутренний размер feedforward блока, от hidden_size до 32768.", "компоненты"),
            "dropout": ("Вероятность dropout в диапазоне [0, 1); применяется при обучении.", "1"),
        })
    rows += section(owner="task:training_result", layer="Обучение L1/L2", guide="L5_training/README.md",
                    prefix="", fields={"benchmarks": ("Имена сохранённых BenchmarkRun: не более одного для L1 и одного для L2. Без полного evidence рекомендация остаётся MANUAL_REVIEW; статус модели не меняется.", None)})
    rows += section(owner="task:training_project", layer="Обучение L1/L2", guide="L5_training/README.md",
                    prefix="", fields={
        "bindings": ("Состав учебного проекта: девять основных ролей, дополнительно TrainingConfig, PipelineDefinition, RunManifest, Report. В каждой роли список ссылок name/path либо name/artifact_role; сохраняются точные версии. Пустая роль означает отсутствие результата, а не успешное выполнение этапа.", None),
        "bindings.*.*.name": ("Имя уже сохранённого объекта в открытом проекте. Снимок сохраняет его JSON и fingerprint; последующая правка исходника не изменяет прежний состав.", None),
        "bindings.*.*.path": ("Путь до конфигурации: список буквальных ключей JSON и неотрицательных индексов. Для результатов выбирается целый объект без path.", None),
        "bindings.*.*.artifact_role": ("Только для ModelArtifact: model-weights или model-contract выбранного TrainingRun/ModelRegistryEntry. Файл проверяется по размеру и SHA-256 без загрузки весов.", None),
        "bindings.*.*.namespace": ("Только для SimulatorConfig: папка формата внутри configs, например soap. Без поля используется simulators. Строчные латинские буквы, цифры, дефис и подчёркивание; назначение не определяется по содержимому физического JSON.", None),
    })
    rows += section(owner="task:training_project_files", layer="Обучение L1/L2", guide="L5_training/README.md",
                    prefix="", fields={"": ("Аргументы не требуются. Создать каталоги и неизменные файлы из выбранного состава; веса, индексы и телеметрия остаются в CAS. Существующая версия не перезаписывается.", None)})
    return rows
