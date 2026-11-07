"""Training L1/L2: определения стадий для публичного MSB Manipulator.pipeline.

Здесь нет своего исполнителя DAG или сценарной физики. Параметры операций
отделены от структуры MSB, поэтому конфигурация не может заменить шаг/ссылку.
"""

from copy import deepcopy

from mission_planner.errors import PlannerError

_OPTIONS = {
    "generation": ({"families", "max_instances", "version_policy"}, {"families", "max_instances"}),
    "teacher": ({"restarts", "physical_checks"}, {"restarts"}),
    "perturbations": ({"per_plan", "seed", "move_slots"}, {"per_plan", "seed", "move_slots"}),
    "selection": ({"max_rollouts", "per_instance", "sampling_mix"}, {"max_rollouts", "per_instance"}),
    "simulation": ({"workers", "diagnostic_every"}, set()),
    "science": ({"enabled", "workers"}, set()),
    "dataset": ({"max_pairs_per_instance"}, set()),
}


def stage_options(section, value):
    """Проверить поля до выполнения первого шага; диапазоны проверяет операция."""
    allowed, required = _OPTIONS[section]
    if not isinstance(value, dict):
        raise PlannerError("TRAINING_PIPELINE_CONFIG_INVALID", f"{section}: нужен объект параметров")
    unknown, missing = set(value) - allowed, required - set(value)
    if unknown or missing:
        raise PlannerError("TRAINING_PIPELINE_CONFIG_INVALID",
                           f"{section}: неизвестные поля {sorted(unknown)}, отсутствуют {sorted(missing)}")
    if section == 'selection':
        from mission_planner.plugins.training.graph_transformer.data.sampling import validate_mix
        validate_mix(value.get('sampling_mix'))
    if section == 'generation':
        from mission_planner.plugins.training.graph_transformer.data.version_policy import validate_policy
        validate_policy(value.get('version_policy'))
    return deepcopy(value)


def dataset_pipeline(configuration, *, source):
    """Определение семи стадий; имя source даёт сохраняемый JSON pipeline.

    Для имени используется встроенный inspect/get_item MSB. Объект source
    допустим для непосредственного Python вызова dataset без добавления в проект.
    """
    if not isinstance(configuration, dict) or set(configuration) != set(_OPTIONS):
        raise PlannerError("TRAINING_PIPELINE_CONFIG_INVALID",
                           "Нужны разделы generation, teacher, perturbations, selection, simulation, science, dataset")
    options = {name: stage_options(name, configuration[name]) for name in _OPTIONS}
    steps = {}
    if isinstance(source, str):
        # @@ — публичный синтаксис MSB для буквального @ в пользовательской строке.
        name = "@" + source if source.startswith("@") else source
        steps["source"] = {"operation": "inspect", "obj": None, "get_item": {"name": name}}
        source = "@source"
    steps["instances"] = {"operation": "generate_training_instances", "obj": source}
    previous = "instances"
    for name, operation, section in (
        ("teacher", "solve_teacher", "teacher"),
        ("perturbed", "perturb_plans", "perturbations"),
        ("selected", "select_simulation_batch", "selection"),
        ("simulated", "simulate_training", "simulation"),
        ("evaluated", "run_science_generator", "science"),
        ("dataset", "build_dataset", "dataset"),
    ):
        steps[name] = {"operation": operation, "obj": "@" + previous, "attributes": options[section]}
        previous = name
    return steps


def training_pipeline(configuration, *, source, training, benchmark):
    """Полный JSON DAG §48: dataset → train → benchmark → register.

    Пороги benchmark задаёт вызывающий до запуска. Неуспешные критерии
    сохраняются в BenchmarkRun, но register_model отвергает такой результат.
    Исключение benchmark блокирует зависимую регистрацию средствами MSB.
    """
    if not isinstance(training, dict) or not isinstance(benchmark, dict):
        raise PlannerError('TRAINING_PIPELINE_CONFIG_INVALID', 'Нужны явные training и benchmark configuration')
    steps = dataset_pipeline(configuration, source=source)
    steps.update({
        'training': {'operation': 'train', 'obj': '@dataset', 'configuration': deepcopy(training)},
        'comparison': {'operation': 'benchmark', 'obj': '@training',
                       'dataset': '@dataset', 'configuration': deepcopy(benchmark)},
        'registry': {'operation': 'register_model', 'obj': '@training', 'benchmark': '@comparison'},
    })
    return steps
