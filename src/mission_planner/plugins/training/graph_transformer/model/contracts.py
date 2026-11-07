"""Training §33: контракт learned L1/L2 до регистрации и выделения весов.

Контракт относится к установленной graph/pointer модели. Здесь проверяются
формат и согласованность метаданных; физику исполняют выбранные L3 плагины.
"""

import json
import math
from functools import lru_cache
from importlib.resources import files

from jsonschema import Draft202012Validator

from mission_planner.errors import PlannerError


@lru_cache(maxsize=1)
def _validator():
    """Схема поставляется вместе с плагином, без сетевого разрешения ссылок."""
    schema = json.loads(files(__package__).joinpath('schemas/model-contract-1.0.json').read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_model_contract(contract):
    """Проверить полный контракт и размеры нормировки; не загружать torch/веса."""
    try:
        json.dumps(contract, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise PlannerError('MODEL_CONTRACT_INVALID', 'ModelContract должен быть конечным JSON') from error
    errors = list(_validator().iter_errors(contract))
    if errors:
        raise PlannerError('MODEL_CONTRACT_INVALID', 'Неполный или неверный ModelContract',
                           paths=[list(error.absolute_path) for error in errors])
    from mission_planner.plugins.training.graph_transformer.inference.graph_size_ood import validate_ranges
    validate_ranges(contract.get('validation_graph_size'))
    from mission_planner.plugins.training.graph_transformer.model.graph import (
        EDGE_FEATURES,
        FEATURE_SCHEMA,
        NODE_FEATURES,
        STATE_FEATURES,
    )
    if contract['input_schema'] != FEATURE_SCHEMA or contract['action_schema'] != 'goal-order-1.0':
        raise PlannerError('MODEL_SCHEMA_UNSUPPORTED', 'Модель несовместима с текущей схемой graph/action')
    if contract['domain_versions']['feature_schema'] != contract['input_schema']:
        raise PlannerError('MODEL_CONTRACT_INVALID', 'Версия признаков противоречит input_schema')
    expected = ['policy', 'p_structural_feasible', 'p_simulation_success', *contract['regression_heads']]
    if contract['output_heads'] != expected:
        raise PlannerError('MODEL_CONTRACT_INVALID', 'Output heads не соответствуют выходам установленной сети')
    sources = contract['head_label_sources']
    if set(sources) != set(expected):
        raise PlannerError('MODEL_CONTRACT_INVALID', 'Каждой выходной голове нужен паспорт label source')
    for head, entry in sources.items():
        if ((entry['label_source'] is not None) != entry['trained']
                or (entry['train_label_count'] > 0) != entry['trained']):
            raise PlannerError('MODEL_CONTRACT_INVALID', 'Необученная голова не имеет подтверждённого label source', head=head)
        if entry['trained']:
            stage = 'gds_imitation_pretrain' if head == 'policy' else 'simulator_value_training'
            if stage not in contract['trained_stages']:
                raise PlannerError('MODEL_CONTRACT_INVALID', 'Голова не обучалась на заявленных стадиях', head=head)
            origin = entry['label_source']
            from mission_planner.plugins.training.graph_transformer.metrics.label_sources import (
                require_physical_origin,
            )
            require_physical_origin(head, origin)
            expected = {'policy': ('teacher', 'L2'), 'p_structural_feasible': ('fast', 'L2'),
                        'p_simulation_success': ('expensive', 'L3'), 'duration_s': ('fast', 'L2')}.get(head)
            if expected is not None and (origin['tier'], origin['stage']) != expected:
                raise PlannerError('MODEL_CONTRACT_INVALID', 'Голова получила label другого уровня', head=head)
    stages = ['gds_imitation_pretrain', 'simulator_value_training', 'pairwise_ranking']
    if (contract['trained_stages'] != stages[:len(contract['trained_stages'])]
            or contract['checkpoint_selection']['stage'] != contract['trained_stages'][-1]):
        raise PlannerError('MODEL_CONTRACT_INVALID', 'Стадии обучения или выбор checkpoint противоречат контракту')
    architecture = contract['architecture_parameters']
    if (architecture['hidden_size'] % architecture['attention_heads'] or
            architecture['feedforward_size'] < architecture['hidden_size']):
        raise PlannerError('MODEL_CONTRACT_INVALID', 'Несогласованные размеры attention/FFN')

    def statistics(value, width, field):
        """Размеры, конечность и положительный scale без выдуманной нормировки."""
        rows = [value[key] for key in ('mean', 'scale', 'minimum', 'maximum')]
        if (any(len(row) != width or any(not math.isfinite(x) for x in row) for row in rows)
                or any(x <= 0 for x in rows[1])
                or any(low > high for low, high in zip(rows[2], rows[3]))):
            raise PlannerError('MODEL_CONTRACT_INVALID', 'Неверная размерность или значения нормировки', field=field)

    for name, width in (('node', len(NODE_FEATURES)), ('edge', len(EDGE_FEATURES)), ('state', 2 * len(STATE_FEATURES))):
        statistics(contract['normalization'][name], width, name)
    for head in contract['regression_heads']:
        if head not in contract['target_normalization']:
            raise PlannerError('MODEL_CONTRACT_INVALID', 'Нет нормировки выходной метрики', head=head)
    for head, value in contract['target_normalization'].items():
        statistics(value, 1, head)
    supported = set(contract['supported_scenarios'])
    requirements = contract['simulator_requirements']['engines']
    covered = {scenario for engine in requirements for scenario in engine['scenarios']}
    if covered != supported:
        raise PlannerError('MODEL_CONTRACT_INVALID', 'Требования симуляторов не покрывают supported_scenarios')
    identities = [engine['simulator'] for engine in requirements]
    if len(identities) != len(set(identities)):
        raise PlannerError('MODEL_CONTRACT_INVALID', 'Повтор симулятора в требованиях модели')
    return contract


def dataset_simulator_requirements(planner, dataset):
    """Прочитать выбранные twin из train instances, не создавать новые данные.

    Один датасет может включать несколько приборов/симуляторов. В контракт
    попадают только профили train split; чужой установленный twin не добавляется.
    """
    from mission_planner.plugins.training.core.storage import by_role, iter_records, read_json
    selected = {}
    for row in iter_records(planner, by_role(dataset, 'instances-index')):
        if row['split'] != 'train':
            continue
        scene = read_json(planner, row['reference'])['intent']['scenario']
        spec = planner.registry.get('twin', scene['profile']['twin']).spec
        if scene['scenario'] not in spec.scenarios:
            raise PlannerError('ENGINE_SCENARIO_MISMATCH', 'Twin не поддерживает сценарий train instance')
        requirement = selected.setdefault(spec.plugin_id, {'simulator': spec.plugin_id,
            'adapter_min_version': spec.plugin_version, 'implementation_digest': spec.implementation_digest,
            'scenarios': set()})
        requirement['scenarios'].add(scene['scenario'])
    return {'engines': [{**selected[key], 'scenarios': sorted(selected[key]['scenarios'])} for key in sorted(selected)]}


def build_model_contract(manifest, *, architecture, parameter_count, heads, stages,
                         identity, weights_sha256, versions, selected, simulator_requirements, head_usage):
    """Сформировать паспорт опубликованных весов без обучения или чтения checkpoint."""
    contract = {'schema_version': 'planner-model-contract-1.0', 'model_id': 'model-' + weights_sha256[:24],
        'role': 'l1_l2_policy_value', 'architecture': 'sparse_graph_transformer_pointer',
        'architecture_parameters': architecture, 'parameter_count': parameter_count,
        'input_schema': manifest['feature_schema'], 'action_schema': manifest['action_schema'],
        'output_heads': ['policy', 'p_structural_feasible', 'p_simulation_success', *heads], 'regression_heads': heads,
        'trained_stages': [stage['name'] for stage in stages], 'hard_constraints_external': True,
        'supported_scenarios': manifest['supported_scenarios'], 'constraint_types': manifest['constraint_types'],
        'domain_versions': {'scenario_schema': '1.0', 'feature_schema': manifest['feature_schema']},
        'type_vocabulary': manifest['type_vocabulary'], 'normalization': manifest['normalization'],
        'validation_graph_size': manifest.get('validation_graph_size'),
        'target_normalization': manifest['target_normalization'], 'training_dataset_id': manifest['dataset_id'],
        'training_run_id': identity, 'weights_sha256': weights_sha256, 'versions': versions,
        'simulator_requirements': simulator_requirements, 'ood_policy': 'fallback_to_gds', 'final_validation_required': True,
        'checkpoint_selection': {'split': 'validation', 'stage': selected['stage'], 'epoch': selected['epoch']},
        'inference_modes': ['neural_proposal_gds_repair', 'neural_guided_search', 'teacher_assist']}
    from mission_planner.plugins.training.graph_transformer.metrics.label_sources import model_sources
    contract['head_label_sources'] = model_sources(manifest, heads, stages, head_usage)
    # Не отдавать вызывающему ссылки на изменяемые поля dataset/configuration.
    return validate_model_contract(json.loads(json.dumps(contract, allow_nan=False)))
