"""Применение/допуск learned L1/L2 и дополнение датасета во всех сценариях.

Здесь нет физических моделей и общих оценок качества: справка объясняет
аргументы inference, benchmark и aggregation. Научные единицы задаёт сценарий.
"""

from mission_planner.domain.configuration_help import section


INFERENCE = {
    "mode": ("Режим L2: teacher_assist — допустимый baseline и ранжирование вариантов; neural_proposal_gds_repair — предложение с внешним repair; neural_guided_search — поиск policy+value по внешним маскам. Затем evaluate выполняет финальную проверку L3.", None),
    "max_expansions": ("Предел раскрытых ветвей нейронного декодера, от 1 до 100000. Обязателен для режимов с нейронными предложениями.", "ветви"),
    "beam_width": ("Число сохраняемых незавершённых ветвей и отдельно завершённых предложений, от 1 до 256; по умолчанию 1 для одного предложения и 8 для поиска.", "ветви"),
    "top_k": ("Максимум выбираемых допустимых продолжений одной ветви, от 1 до 256; по умолчанию 1 для одного предложения и 4 для поиска.", "продолжения"),
    "max_steps": ("Предел шагов декодера от 1 до 100000, включая завершение EOS; дополнительно ограничивается числом целей плюс один. Без EOS предложение не считается готовым.", "шаги"),
    "max_nodes": ("Предел узлов графа перед нейронным декодированием, от 1 до 100000, по умолчанию 20000. Общий предел памяти задания действует независимо от этого ограничения.", "узлы"),
    "minimum_action_probability": ("Порог вероятности продолжения после внешней маски допустимости, в [0,1]; по умолчанию 0. Не отменяет запреты физических ограничений.", "1"),
    "max_repairs": ("Сколько предложений допускается передать в физический GDS repair, от 1 до 256; по умолчанию 1. Отвергнутые попытки входят в расход поиска.", "попытки"),
    "teacher_restarts": ("Только teacher_assist: число дополнительных структурных вариантов от 1 до 100. Сначала сохраняется baseline с исходным seed; варианты используют seed+1, seed+2 и далее. Учителя выбирает адаптер прибора.", "запуски"),
    "policy_weight": ("Обязателен для neural_guided_search, строго между 0 и 1. Вес нормированного по длине log-probability; вес прогноза value равен 1 минус policy_weight. Автоматического выбора нет.", "1"),
    "objective_preference": ("Обязательны для teacher_assist и neural_guided_search: явно заданные веса objective:<имя> обученных value heads. Нужен хотя бы один положительный вес; прогноз не заменяет физический repair и L3.", None),
    "objective_preference.*": ("Неотрицательный конечный вес выбранной научной метрики в обратных единицах этой метрики. Веса задаёт пользователь, автоматического подбора нет.", "1 / единица метрики"),
    "ood_range_tolerance": ("Неотрицательный допустимый выход признаков за обучающие min/max, делённый на train scale; по умолчанию 0. Неизвестный тип или схема по-прежнему требуют отказа от модели.", "1"),
}

OUTER = {
    "offspring_multiplier": ("Во сколько раз увеличить pool потомков перед learned отбором дорогих оценок L2–L4, от 1 до 32. Benchmark L1 требует значение не меньше 2.", "1"),
    "exploration_fraction": ("Доля мест для случайного исследования среди отобранных потомков, в [0,1]; остальные выбираются по предсказанным Pareto fronts/crowding. Benchmark L1 требует значение меньше 1.", "1"),
    "ood_range_tolerance": INFERENCE["ood_range_tolerance"],
    "use_pareto_archive": ("Добавлять фактически рассчитанный недоминируемый фронт к контексту отбора. Архив не выдаётся как новые proposals; этот режим отдельно входит в L1 benchmark допуск.", None),
    "objective_preferences": ("Необязательные неотрицательные веса objectives по их именам, без префикса objective:. Задают порядок внутри одного предсказанного Pareto front. null сохраняет crowding distance pymoo.", None),
    "objective_preferences.*": ("Конечный вес в обратных единицах метрики. Нужен хотя бы один положительный вес; направление min/max берётся из objective contract.", "1 / единица метрики"),
}

BENCHMARK = {
    "role": ("Отдельно проверяемая роль: l1 или l2; по умолчанию l2. Допуск одной роли не разрешает применение другой.", None),
    "confidence": ("Доверительный уровень сравнений по независимым семействам, строго между 0 и 1. Внутрисемейные планы не считаются независимыми наблюдениями.", "1"),
    "minimum_test_families": ("Минимум независимых test families для критериев допуска: не меньше 2 и не больше max_instances.", "семейства"),
    "max_instances": ("Общая верхняя квота test и ood_test задач, не больше 100000; квоты splits задаются внутри этого числа.", "задачи"),
    "split_limits": ("Отдельные положительные квоты test и ood_test. Их сумма не превышает max_instances; для L1 обе задаются явно.", None),
    "split_limits.test": ("Максимум задач обычной тестовой выборки; не используется для обучения или подбора checkpoint.", "задачи"),
    "split_limits.ood_test": ("Максимум задач вне обучающего распределения; исходы и fallback публикуются отдельно.", "задачи"),
    "max_ranking_pairs": ("Квота пар для сравнения value ranking. Также задаёт начальные квоты диагностики, если diagnostics.max_episodes_per_split не указан.", "пары"),
    "ranking_preference": ("Явные веса общих regression objectives для проверки порядка пар; это заявленная предпочтительность пользователя, а не новая научная метрика.", None),
    "ranking_preference.*": ("Конечный неотрицательный вес objective:<имя>, с обратной единицей соответствующего показателя; нужен хотя бы один положительный вес.", "1 / единица метрики"),
    "maximum_failure_increase": ("Допустимая верхняя граница вероятности нового отказа по независимым test families, в [0,1]. Отказ означает потерю успеха относительно классического метода; используется доверительный интервал.", "1"),
    "minimum_cost_reduction": ("Требуемая относительная экономия измеренного wall времени относительно классического решателя, в [0,1). Критерий использует нижнюю границу семейного доверительного интервала.", "1"),
    "minimum_structural_feasible_fraction": ("Обязательный для L2 заранее заданный минимум доли допустимых test планов после repair, строго больше 0 и не больше 1. Знаменатель — все test задачи, включая отказы. Это наблюдаемая доля, не доверительная граница. В L1 доля фронтов имеет иной смысл и этот L2 порог не применяется.", "1"),
    "minimum_ranking_gain": ("Требуемое превышение точности парного ранжирования над 0.5, строго между 0 и 0.5.", "1"),
    "objective_absolute_tolerance": ("Неотрицательные абсолютные допуски по всем objectives. Ключи должны точно совпадать с метриками test задач; допуски фиксируются до расчёта.", None),
    "objective_absolute_tolerance.*": ("Допустимое ухудшение этой компоненты в её исходных физических единицах; ноль означает отсутствие разрешённого ухудшения.", "единица метрики"),
    "previous_model_entry": ("Имя прежней PRODUCTION записи для той же роли и сценария. Единственная подходящая запись выбирается автоматически; при нескольких выбор обязателен.", None),
    "diagnostics": ("Квоты сохранённых measured episodes и интервалы вероятностей для Brier/Spearman; эта стадия не запускает L3/L4 повторно.", None),
    "diagnostics.max_episodes_per_split.test": ("Квота test episodes для диагностики прогноза, от 1 до 100000.", "эпизоды"),
    "diagnostics.max_episodes_per_split.ood_test": ("Квота ood_test episodes для диагностики прогноза и отказа от модели, от 1 до 100000.", "эпизоды"),
    "diagnostics.calibration_bins": ("Строго возрастающие границы bins от 0 до 1 включительно. В пустом bin средние остаются null; выход прогноза за [0,1] не обрезается.", "1"),
    "inference": ("Проверяемый режим и параметры применения learned L2. После допуска PRODUCTION этот контракт должен совпадать при реальном применении.", None),
}

OUTER_BENCHMARK = {
    "generations": ("Положительное число поколений L1; одинаковое для классического и learned поиска.", "поколения"),
    "population": ("Размер популяции L1 не меньше 4; задаётся до сравнения методов.", "кандидаты"),
    "variables_by_family": ("Словарь family_id → непустой список decision variables. Learned L1 benchmark поддерживает preferred_start и duration.", None),
    "variables_by_family.*.*.kind": ("preferred_start меняет предпочтительное начало цели; duration — её длительность. Оба входа передаются в настоящий L2–L4.", None),
    "variables_by_family.*.*.goal_id": ("Идентификатор цели в задачах данного семейства.", None),
    "variables_by_family.*.*.bounds": ("Две конечные строго возрастающие границы времени/длительности; проверяются до построения фронта.", "s"),
    "learned_outer": ("Параметры learned отбора L1. model_entry здесь не задаётся: кандидата выбирает объект операции benchmark.", None),
    "hypervolume": ("Фиксированные масштабы и reference point для HV. Отчёт отдельно проверяет покоординатное покрытие фронта в физических единицах.", None),
    "hypervolume.scales.*": ("Положительный масштаб соответствующего objective в его физических единицах; нормирование задано до получения фронтов.", "единица метрики"),
    "hypervolume.reference_point.*": ("Заранее выбранная reference point компонента в исходных единицах objective; направление min/max преобразуется кодом.", "единица метрики"),
    "hypervolume.absolute_tolerance": ("Неотрицательный допуск ухудшения HV после нормирования всеми заданными scales.", "1"),
}

AGGREGATION = {
    "seed": ("Seed воспроизводимого разрешения равного приоритета планов при отборе внутри семейства.", None),
    "max_ensemble_parameters": ("Общий бюджет параметров всех одновременно загружаемых моделей ансамбля. Глобальный RAM бюджет задания проверяется независимо.", "параметры"),
    "max_instances": ("Общий предел новых train задач, от 1 до 1000000; превышение отклоняется, а не обрезает train набор молча.", "задачи"),
    "max_proposals_per_model": ("Максимум предложений каждой модели на одну задачу, от 1 до 256.", "предложения"),
    "max_rollouts": ("Целая неотрицательная квота отобранных планов для дорогих физических labels. Не ограничивает все вложенные native вызовы L3/assessment; их стоимость учитывается отдельно.", "планы"),
    "selection_priority": ("Упорядоченные уникальные критерии: ood, disagreement (от учителя), model_disagreement (план предложен частью моделей), high_uncertainty, window_boundary, physical_boundary, pareto_improvement, prediction_error. Внутри семьи порядок лексикографический; между семьями — по одному плану за проход. Это отбор для измерения, не сами labels.", None),
    "variance_thresholds": ("Явные пороги выборочной дисперсии общих обученных heads. Для high_uncertainty нужны минимум две разные модели, непустые пороги и одинаковые паспорта величин: единицы, определение, producer, fidelity. Несравнимые прогнозы не объединяются.", None),
    "variance_thresholds.*": ("Конечный неотрицательный порог межмодельной дисперсии данной метрики. Разные компоненты сохраняются отдельно.", "(единица метрики)²"),
    "window_boundary_s": ("Неотрицательный конечный порог близости действия к границе допустимого временного окна. Критерий window_boundary срабатывает, когда минимальный запас до границы не больше порога.", "s"),
    "physical_boundary": ("Полосы около явно заданных физических границ обученных L3/L4 heads. Прогноз помогает отбору; физическую допустимость проверяет исполнитель.", None),
    "physical_boundary.*": ("Граница одной обученной величины: bound, side, distance, unit. Для ограничения всей траектории нужна head её экстремума, а не только конечного состояния.", None),
    "physical_boundary.*.bound": ("Конечная граница в явно заданной unit; автоматического инженерного предела нет.", "unit"),
    "physical_boundary.*.side": ("lower — допустимые значения выше bound; upper — ниже. Знак запаса положителен с допустимой стороны.", None),
    "physical_boundary.*.distance": ("Неотрицательная ширина полосы по обе стороны bound. Равенство порогу включается.", "unit"),
    "physical_boundary.*.unit": ("Единица bound/distance, совместимая с паспортом head; перевод выполняется явно.", None),
    "pareto_improvement": ("Средний прогноз прироста hypervolume по ансамблю относительно измеренного train архива той же физической задачи. Не подтверждает реальное улучшение или калиброванный EHVI.", None),
    "pareto_improvement.objectives": ("Разные обученные objective:<имя> с паспортом и направлением min/max. Вектор может содержать плановые и физические цели.", None),
    "pareto_improvement.scales": ("Фиксированные положительные масштабы каждой координаты; объём после нормировки безразмерный.", None),
    "pareto_improvement.scales.*": ("Положительный масштаб цели в её явно заданной units. Не оценивается по кандидатам или test.", "units"),
    "pareto_improvement.reference_point": ("Явная точка отсчёта dominated hypervolume по всем objectives.", None),
    "pareto_improvement.reference_point.*": ("Конечная координата reference point; область за ней не добавляет hypervolume.", "units"),
    "pareto_improvement.units": ("Единицы всех координат reference_point и scales.", None),
    "pareto_improvement.units.*": ("Единица должна быть совместима с исходной единицей обученной цели.", None),
    "pareto_improvement.minimum_improvement": ("Неотрицательный порог среднего HVI; выбирается строго больший прогноз. Нет архива или модель OOD — оценка недоступна.", "1"),
    "pareto_improvement.max_archive_points": ("Положительный предел разных сохранённых векторов на физическую задачу. Проверяется до выделения массива; молчаливого обрезания нет.", "точки"),
    "prediction_error": ("Сравнение сохранённых прогнозов с фактическими L3/L4 labels того же плана и паспорта величины. Используются только train episodes.", None),
    "prediction_error.scope": ("instance — точный физический вход; family — явно заданное семейство. Соседство по произвольному расстоянию не вычисляется.", None),
    "prediction_error.thresholds": ("Явные абсолютные пороги ошибки каждой физической/science head.", None),
    "prediction_error.thresholds.*": ("Порог одной обученной величины: absolute и unit; отсутствие сравнения остаётся неизвестным.", None),
    "prediction_error.thresholds.*.absolute": ("Неотрицательный абсолютный порог; прошлое расхождение срабатывает при строго большей ошибке.", "unit"),
    "prediction_error.thresholds.*.unit": ("Совместимая единица для обеих величин и порога ошибки.", None),
    "evidence": ("Обязательная сохранённая история для pareto_improvement/prediction_error. Источники и CAS hashes сохраняются в provenance; test/validation labels не читаются.", None),
    "evidence.datasets": ("Разные имена DatasetManifest текущего проекта. Пересечение физического входа/family между splits запрещено.", None),
    "evidence.max_episodes": ("Положительная квота строк всех выбранных индексов, включая held-out; проверяется до весов и по мере чтения. Повтор CAS episode учитывается в labels один раз.", "записи"),
    "evidence.max_instances": ("Положительная квота входов истории для проверки splits. Тела episodes validation/test/OOD не участвуют в отборе.", "входы"),
    "search": ("Параметры нейронного декодирования предложений для пополнения train. Проверка физики выполняется отдельной стадией после отбора.", None),
}


def entries():
    """Совпадающие контракты описываются один раз с точными путями их вызовов."""
    rows = []
    for owner, prefix in (("operation:propose", "configuration"),
                          ("ScenarioSnapshot", "config.learned_scheduler.search"),
                          ("operation:benchmark", "configuration.inference"),
                          ("BenchmarkRun", "configuration.inference")):
        rows += section(owner, prefix, layer="L2", guide="scenarios/training/TRAINING.md", fields=INFERENCE)
    rows += section("ScenarioSnapshot", "config", layer="L1/L2", guide="scenarios/training/TRAINING.md", fields={
        "learned_scheduler": ("Настройки L2 при выборе profile.scheduler=learned: запись модели и её search контракт.", None),
        "learned_scheduler.model_entry": ("Имя ModelRegistryEntry в текущем проекте. Рабочий режим требует PRODUCTION допуска L2; экспериментальная модель разрешена в sandbox/benchmark.", None),
        "learned_scheduler.search": ("Режим, бюджеты и явно заданные предпочтения learned L2; repair и fallback выполняет GDS.", None),
        "learned_outer": ("Настройки learned L1 при profile.outer=learned. В Pareto archive попадают фактические оценки L2–L4, не прогнозы.", None),
        "learned_outer.model_entry": ("Имя активной ModelRegistryEntry с отдельным допуском L1 для рабочего применения.", None),
    })
    rows += section("operation:propose", "", layer="L1/L2", guide="scenarios/training/TRAINING.md", fields={
        "model_entry": ("Имя записи модели в текущем проекте; операция сохраняет предложение с GDS repair и диагностикой fallback.", None),
        "configuration": ("Режим и параметры learned L2; см. поля вложенного объекта.", None),
        "request": ("Публичный запрос: planner-inference-request-1.0 для плана L2 либо outer-planner-inference-1.0 для отбора кандидатов L1. Альтернатива model_entry/configuration.", None),
    })
    rows += section("operation:propose", "request", layer="L1/L2", guide="scenarios/training/README.md", fields={
        "schema_version": ("planner-inference-request-1.0 — L2 план; outer-planner-inference-1.0 — L1 value/ranking кандидатов с обязательной последующей проверкой L2–L4.", None),
        "model_id": ("ModelContract.model_id ровно одного сохранённого checkpoint. Автоматического выбора latest нет.", None),
    })
    rows += section("operation:propose", "request", layer="L2", guide="scenarios/training/INFERENCE.md", fields={
        "scenario": ("Полный сериализованный ExperimentIntent, включая ScenarioSnapshot, цели, decisions и blocks. При MSB вызове должен совпасть с объектом propose.", None),
        "partial_plan": ("Упорядоченный prefix полных Action. Его действия фиксируются, не повторяются декодером и сохраняются после repair/fallback.", None),
        "current_state": ("Текущие признаки decoder, полученные make_context или заданные явно в его схеме. Не заменяют физический checkpoint/начальные условия intent и обязательную L3 проверку.", None),
        "current_state.schema_version": ("planning-graph-1.2: фиксированный порядок и единицы decoder features.", None),
        "current_state.context_sha256": ("SHA-256 полного intent и prefix; устаревшее состояние отклоняется до весов.", None),
        "current_state.features": ("Все STATE_FEATURES: конечные значения в единицах схемы либо null. Время, остаток горизонта и доля выбранного сверяются с prefix.", None),
        "current_state.features.*": ("Значение decoder feature в единицах planning-graph-1.2; неизвестная физическая величина остаётся null, не нулём.", "по схеме признаков"),
        "valid_action_mask": ("Внешняя маска следующего шага, полученная make_context. Сверяется с текущим hard_mask прибора; расширять её прогнозом нельзя.", None),
        "valid_action_mask.schema_version": ("Версия planner-action-mask-1.0; последняя позиция allowed — завершение EOS.", None),
        "valid_action_mask.context_sha256": ("SHA-256 той же задачи/prefix, что в current_state.", None),
        "valid_action_mask.goal_ids": ("Точный порядок goal IDs в graph; размер allowed равен числу целей плюс EOS.", None),
        "valid_action_mask.allowed": ("Boolean-вектор целей и EOS. Запрос должен совпасть с внешней маской адаптера, иначе он считается устаревшим.", None),
        "search": ("Параметры beam: beam_width/top_k обязательны; остальные бюджеты можно задать явно.", None),
        "fallback": ("Явная реакция на OOD или ошибку модели. Отключённый fallback означает отказ запроса, а не разрешение недостоверного прогноза.", None),
        "fallback.engine": ("plugin_id классического runtime_scheduler учебного адаптера: gds у штатных приборов либо собственный solver расширения.", None),
        "fallback.on_ood": ("true разрешает классический solver при OOD; false завершает запрос ошибкой.", None),
        "fallback.on_failure": ("true разрешает классический solver при ошибке модели/отсутствии допустимого предложения; false завершает запрос ошибкой. Ошибки solver и отмена не скрываются.", None),
    })
    request_search = {key: value for key, value in INFERENCE.items() if key in (
        'beam_width', 'top_k', 'max_nodes', 'max_repairs', 'minimum_action_probability', 'ood_range_tolerance')}
    request_search.update({
        'mode': ('beam: policy beam с внешней маской и последующим классическим repair. JSON протокол не включает отсутствующий MCTS.', None),
        'max_steps': ('Предел новых шагов после partial_plan, включая EOS. По умолчанию число оставшихся целей плюс один.', 'шаги'),
        'max_expansions': ('Предел раскрытий до 100000. Если пропущен — beam_width × top_k × max_steps; при превышении 100000 требуется явно задать меньший бюджет.', 'ветви'),
    })
    rows += section('operation:propose', 'request.search', layer='L2', guide='scenarios/training/INFERENCE.md', fields=request_search)
    rows += section('operation:propose', 'request', layer='L1', guide='scenarios/training/OUTER_INFERENCE.md', fields={
        'instance': ('Контекст L1: полный intent, явный порядок целей, переменные, настройки и бюджеты. В MSB intent должен совпасть с объектом propose.', None),
        'instance.intent': ('Полный сериализованный ExperimentIntent с физическими входами, seed и определениями objectives. Используйте intent.to_dict().', None),
        'instance.goal_order': ('Массив goal IDs в исходном порядке; сохраняет порядок после сортировки ключей JSON.', None),
        'instance.variables': ('Порядок координат decision_vector. Каждый элемент задаёт kind, bounds, type и ссылку на цель/параметр. Learned value поддерживает preferred_start и duration.', None),
        'instance.configuration': ('Настройки L1 selector. Все влияют на контракт отдельного допуска benchmark.', None),
        'instance.budgets': ('Явные квоты запроса до загрузки весов. Общий лимит RAM/CPU задания задаётся независимо в настройках ресурсов.', None),
        'instance.budgets.max_candidates': ('Максимальное число предложений входной population.', 'кандидаты'),
        'instance.budgets.max_archive_points': ('Максимальное число сохранённых точек pareto_archive.', 'точки'),
        'instance.budgets.max_nodes': ('Максимальное число узлов графа каждого кандидата.', 'узлы'),
        'instance.budgets.max_parameters': ('Максимальное число параметров загружаемой модели.', 'параметры'),
        'instance.budgets.max_weight_bytes': ('Максимальный размер файла весов до его загрузки.', 'байты'),
        'instance.generation': ('Индекс текущего поколения от нуля, строго меньше generation_budget; входит в seed случайного exploration.', 'поколения'),
        'instance.generation_budget': ('Полный бюджет поколений данного поиска. Должен совпасть с L1 benchmark допуска.', 'поколения'),
        'population': ('Кандидаты внешнего optimizer.ask: список объектов decision_vector. Дубли, неверная размерность, выход за bounds и нецелые int решения отклоняются.', None),
        'pareto_archive': ('Только ссылки на сохранённые успешные PlanEvaluation/L3 и нужный L4; создаются save_outer_observation. Векторы — фактический результат repair. Прогнозы сюда не передаются.', None),
        'objective_preferences': OUTER['objective_preferences'],
        'objective_preferences.*': OUTER['objective_preferences.*'],
        'n_proposals': ('Сколько различных кандидатов выбрать из population. Не больше её размера; все выбранные решения ещё требуют L2 и нужные L3/L4.', 'кандидаты'),
    })
    rows += section('operation:propose', 'request.instance.configuration', layer='L1', guide='scenarios/training/OUTER_INFERENCE.md',
                    fields={key: value for key, value in OUTER.items() if not key.startswith('objective_preferences')})
    for owner, prefix in (("ScenarioSnapshot", "config.learned_outer"),
                          ("operation:benchmark", "configuration.learned_outer"),
                          ("BenchmarkRun", "configuration.learned_outer")):
        rows += section(owner, prefix, layer="L1", guide="scenarios/training/L1_BENCHMARK.md", fields=OUTER)
    for owner in ("operation:benchmark", "BenchmarkRun"):
        rows += section(owner, "configuration", layer="Обучение L1/L2", guide="scenarios/training/BENCHMARK_REPORT.md", fields=BENCHMARK)
        rows += section(owner, "configuration", layer="Обучение L1", guide="scenarios/training/L1_BENCHMARK.md", fields=OUTER_BENCHMARK)
    rows += section("operation:benchmark", "", layer="Обучение L1/L2", guide="scenarios/training/BENCHMARK_REPORT.md", fields={
        "": ("Сравнить завершённый TrainingRun до регистрации либо сохранённую модель; одинаковые test/OOD задачи и критерии для выбранной роли L1/L2.", None),
        "dataset": ("Имя или объект DatasetManifest с закреплёнными test/ood_test splits обучающего набора кандидата.", None),
        "configuration": ("Роль, квоты, параметры методов и критерии допуска, зафиксированные до получения результатов.", None),
    })
    for owner in ("operation:collect_model_plans", "operation:dataset_aggregation"):
        rows += section(owner, "", layer="Обучение L1/L2", guide="scenarios/training/TRAINING.md", fields={
            "models": ("Список 1–16 имён/объектов завершённых TrainingRun или активных записей реестра с разными weights hashes и measured-value training. Для variance нужны минимум две модели.", None),
            "configuration": ("Бюджеты и критерии отбора новых train trajectories. Validation/test/OOD holdouts не изменяются.", None),
        })
        rows += section(owner, "configuration", layer="Обучение L1/L2", guide="scenarios/training/TRAINING.md", fields=AGGREGATION)
        rows += section(owner, "configuration.search", layer="Обучение L2", guide="scenarios/training/TRAINING.md", fields={
            key: value for key, value in INFERENCE.items() if key not in ("max_repairs", "teacher_restarts")})
    # Поля физических rollout и delta dataset совпадают с отдельными операциями.
    from mission_planner.scenarios.configuration_help.training import entries as training_entries
    aliases = {"operation:simulate_training": "simulation", "operation:run_science_generator": "science", "operation:build_dataset": "dataset"}
    rows += [{**row, "owner": "operation:dataset_aggregation", "path": [aliases[row["owner"]], *row["path"]]}
             for row in training_entries() if row["owner"] in aliases]
    rows += section("operation:dataset_aggregation", "", layer="Обучение L1/L2", guide="scenarios/training/TRAINING.md", fields={
        "instances": ("Имя новой группы TrainingInstances, содержащей только train задачи; пересечение с закреплёнными holdouts запрещено.", None),
        "simulation": ("Аргументы L3 для отобранных планов: workers, diagnostic_every.", None),
        "science": ("Аргументы отдельной стадии L4: enabled, workers.", None),
        "dataset": ("Аргументы build_dataset для новой delta, включая max_pairs_per_instance.", None),
    })
    rows += section("operation:merge_datasets", "", layer="Обучение L1/L2", guide="scenarios/training/TRAINING.md", fields={
        "delta": ("Имя или объект DatasetManifest с дополнением train; исходные holdout refs сохраняются в новой версии.", None),
    })
    rows += section("operation:promote_model", "", layer="Обучение L1/L2", guide="scenarios/training/BENCHMARK_REPORT.md", fields={
        "state": ("Новое состояние записи модели: VALIDATED/PRODUCTION требуют пройденных критериев и неизменных evidence; REJECTED/RETIRED запрещают дальнейшее применение.", None),
        "benchmark": ("Имя одного завершённого BenchmarkRun для требуемой роли. Задайте benchmark или benchmarks, не оба поля.", None),
        "benchmarks": ("Список завершённых BenchmarkRun для разных ролей; одна запись на роль. L1 и L2 допускаются независимо.", None),
    })
    rows += section("operation:register_model", "", layer="Обучение L1/L2", guide="scenarios/training/MODEL_REGISTRY.md", fields={
        "benchmark": ("Имя или объект успешного BenchmarkRun для выбранного TrainingRun. В MSB pipeline допустима ссылка @comparison. Проверяются веса, dataset, версии и сохранённые критерии.", None),
        "benchmarks": ("Альтернатива benchmark: список имён/объектов, не более одного для L1 и одного для L2. Неуспешная проверка любой роли запрещает регистрацию.", None),
    })
    return rows
