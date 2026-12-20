"""Training L1/L2: определения стадий для публичного MSB Manipulator.pipeline.

Здесь нет своего исполнителя DAG или сценарной физики. Параметры операций
отделены от структуры MSB, поэтому конфигурация не может заменить шаг/ссылку.
"""

from copy import deepcopy

from planner.errors import PlannerError
from planner.plugins.training.core.contracts import DATASET_STAGES, validate_teacher


def stage_options(section, value):
    """Проверить поля до выполнения первого шага."""
    if section == 'generation':
        allowed, required = {'families', 'max_instances', 'version_policy'}, {'families', 'max_instances'}
    else:
        stage = DATASET_STAGES[section]
        allowed, required = stage.properties.keys(), set(stage.required)
    if not isinstance(value, dict):
        raise PlannerError("TRAINING_PIPELINE_CONFIG_INVALID", f"{section}: нужен объект параметров")
    unknown, missing = set(value) - allowed, required - set(value)
    if unknown or missing:
        raise PlannerError("TRAINING_PIPELINE_CONFIG_INVALID",
                           f"{section}: неизвестные поля {sorted(unknown)}, отсутствуют {sorted(missing)}")
    if section == 'teacher':
        validate_teacher(**value)
    if section == 'selection':
        from planner.plugins.training.graph_transformer.data.batches.sampling import validate_mix
        validate_mix(value.get('sampling_mix'))
    if section == 'generation':
        from planner.plugins.training.graph_transformer.data.version_policy import validate_policy
        validate_policy(value.get('version_policy'))
    return deepcopy(value)


def batch_steps(sections, previous, *, output='dataset'):
    """Цепочка от имеющихся планов или новых задач до manifest."""
    steps = {}
    for section in sections:
        stage = DATASET_STAGES[section]
        name = output if section == 'dataset' else stage.step
        options = stage_options(section, sections[section])
        steps[name] = {'operation': stage.operation, 'obj': '@' + previous, 'attributes': options}
        previous = name
    return steps


def dataset_pipeline(configuration, *, source):
    """Определение семи стадий; имя source даёт сохраняемый JSON pipeline.

    Для имени используется встроенный inspect/get_item MSB. Объект source
    допустим для непосредственного Python вызова dataset без добавления в проект.
    """
    sections = ('generation', *DATASET_STAGES)
    if not isinstance(configuration, dict) or set(configuration) != set(sections):
        raise PlannerError("TRAINING_PIPELINE_CONFIG_INVALID", "Нужны разделы " + ", ".join(sections))
    stage_options('generation', configuration['generation'])
    steps = {}
    if isinstance(source, str):
        # @@ — публичный синтаксис MSB для буквального @ в пользовательской строке.
        name = "@" + source if source.startswith("@") else source
        steps["source"] = {"operation": "inspect", "obj": None, "get_item": {"name": name}}
        source = "@source"
    steps["instances"] = {"operation": "generate_training_instances", "obj": source}
    steps.update(batch_steps({key: configuration[key] for key in DATASET_STAGES}, 'instances'))
    return steps


def training_pipeline(configuration, *, source, training, benchmark):
    """Полный JSON DAG §48: dataset, train, benchmark, register.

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
