"""Training §11: сохранённая последовательность и labels, без запуска L2/L3/L4.

Контракт общий для graph/action plugins. Маски проверяются в упакованном виде:
чужой shape не может вызвать выделение огромного массива при распаковке.
"""

import base64
import binascii
import json
import math
from functools import lru_cache
from importlib.resources import files

from jsonschema import Draft202012Validator

from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.model.graph import FEATURE_SCHEMA, STATE_FEATURES


def mask_bytes(value):
    """Проверить shape, точный размер base64 и нулевой padding до numpy allocation."""
    try:
        shape, bits = value['shape'], value['bits']
        if (not isinstance(shape, list) or len(shape) != 2
                or any(type(size) is not int or size < 1 for size in shape)
                or not isinstance(bits, str)):
            raise ValueError('shape/bits')
        cells = shape[0] * shape[1]
        size = (cells + 7) // 8
        if len(bits) != 4 * ((size + 2) // 3):
            raise ValueError('encoded size')
        raw = base64.b64decode(bits, validate=True)
        if len(raw) != size or base64.b64encode(raw).decode('ascii') != bits:
            raise ValueError('byte size or noncanonical base64')
        if cells % 8 and raw[-1] >> (cells % 8):
            raise ValueError('nonzero padding')
    except (KeyError, TypeError, ValueError, binascii.Error) as error:
        raise PlannerError('TRAINING_MASK_INVALID', 'Неверные размеры, кодировка или padding масок действий') from error
    return raw


def initial_summary(state):
    """Именованные decoder features: неизвестные физические величины остаются null."""
    if len(state) != 2 * len(STATE_FEATURES) or any(flag not in (0., 1.) for flag in state[1::2]):
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Неверная размерность или missing flags состояния')
    return {name: state[2 * index] if state[2 * index + 1] else None for index, name in enumerate(STATE_FEATURES)}


def canonical_fields(episode, record, labels):
    """Дополнить готовую episode полями §11; не угадывать результаты или версии."""
    spec = record['generator']
    version = record.get('generator_version', spec.get('plugin_version'))
    if version is None and spec.get('model_hash'):
        version = 'sha256:' + spec['model_hash']
    parameters = record.get('generator_parameters')
    if parameters is not None and record.get('perturbation'):
        parameters = {**parameters, 'perturbation': record['perturbation']}
    episode['generator'].update(engine_version=version, parameters=parameters)
    episode['plan'] = record['actions']
    episode['initial_state'] = initial_summary(episode['state_trace_summary'][0])
    episode['objective_vector_fast'] = {'duration_s': episode['metrics']['duration_s']}
    episode['simulation'] = None
    episode['science_evaluation'] = None
    episode['robustness_ref'] = labels.get('robustness_ref') if labels is not None else None
    if labels is not None:
        if labels['simulation_success'] is not None:
            episode['simulation'] = {'success': labels['simulation_success'], 'final_state': labels['physical_outcome'],
                                     'reference': episode['evaluation_ref'], 'field': 'physical_outcome'}
            from planner.plugins.training.graph_transformer.metrics.physical_labels import (
                validate_sources,
            )
            episode['simulation']['label_sources'] = validate_sources(labels.get('physical_label_sources'), labels['physical_outcome'])
        if labels.get('science') is not None:
            # Covariance, images и подробный inference остаются в одном исходном
            # label artifact; episode хранит ссылку и паспорт уровня результата.
            episode['science_evaluation'] = {'reference': episode['evaluation_ref'], 'field': 'science',
                                             'fidelity': labels['science']['fidelity']}
            from planner.plugins.training.graph_transformer.metrics.science_labels import (
                metric_sources,
            )
            episode['science_evaluation']['label_sources'] = metric_sources(
                labels['science'].get('provenance', {}).get('training_labels', {}).get('metrics'))
            names = {item['metric'] for item in episode['objective_definitions'].values() if item['source'] == 'science'}
            episode['science_evaluation']['metric_values'] = {name: value
                for name, value in labels['science'].get('metrics', {}).items()
                if name in names and type(value) in (int, float) and math.isfinite(value)}
        for violation in labels.get('violations', []):
            if violation not in episode['violations']:
                episode['violations'].append(violation)
    episode['provenance'].update(initial_state_scope='decoder_features', state_schema=FEATURE_SCHEMA,
        generator_metadata='recorded' if version is not None and parameters is not None else 'incomplete_archive',
        fast_metric_units={'duration_s': 's'}, mask_encoding='base64-packbits-little')
    from planner.plugins.training.graph_transformer.metrics.label_sources import (
        episode_sources,
        label_groups,
    )
    episode['label_sources'] = episode_sources(episode)
    episode.update(label_groups(episode))
    return episode


@lru_cache(maxsize=1)
def _validator():
    """JSON Schema поставляется внутри wheel и не требует доступа к сети."""
    schema = json.loads(files(__package__).joinpath('schemas/training-episode-1.0.json').read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_episode(value, *, graph=None):
    """Проверить запись перед публикацией/forward без распаковки матрицы T×N."""
    try:
        # Не создавать ещё одну полную строковую копию episode в памяти.
        for _ in json.JSONEncoder(allow_nan=False).iterencode(value):
            pass
    except (TypeError, ValueError) as error:
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Episode должна быть конечным JSON') from error
    error = next(_validator().iter_errors(value), None)
    if error is not None:
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Неполный или неверный контракт episode; пересоберите dataset',
                           path=list(error.absolute_path))
    steps, width = value['valid_action_masks']['shape']
    targets, eligible, states = value['teacher_actions'], value['policy_eligible'], value['state_trace_summary']
    ids = value['action_goal_ids']
    known_generator = value['generator']['engine_version'] is not None and value['generator']['parameters'] is not None
    if value['provenance']['generator_metadata'] != ('recorded' if known_generator else 'incomplete_archive'):
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Неизвестные параметры/версия генератора должны быть обозначены явно')
    engine = value['generator'].get('engine', {})
    expected_version = 'sha256:' + engine['model_hash'] if engine.get('model_hash') else engine.get('plugin_version')
    if expected_version is not None and value['generator']['engine_version'] != expected_version:
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Версия generator противоречит сохранённому паспорту/весам')
    if (steps != len(targets) or steps != len(eligible) or steps != len(states)
            or width != len(ids) + 1 or targets[-1] != len(ids)
            or any(type(target) is not int for target in targets)
            or any(target >= len(ids) for target in targets[:-1])):
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Несогласованные mask/state/teacher dimensions или EOS')
    if graph is not None and ids != graph['goal_ids']:
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Action dictionary не соответствует исходному graph')
    raw = mask_bytes(value['valid_action_masks'])
    positions = {goal: index for index, goal in enumerate(ids)}
    actions = sorted((item for item in value['plan'] if item['goal_id'] in positions),
                     key=lambda item: (item['start_s'], item['name']))
    if targets != [positions[item['goal_id']] for item in actions] + [len(ids)]:
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Teacher sequence не соответствует сохранённому плану')
    # Older saved episodes only recorded the structural check in this contract.
    teacher_status = value['provenance'].get('physical_teacher_status')
    if teacher_status is not None and value['provenance']['label_scope'] != 'physical':
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Статус физической проверки требует соответствующего источника')
    policy_feasible = value['structural_feasible'] and (teacher_status is None or teacher_status == 'FEASIBLE')
    for step, (target, allowed, state) in enumerate(zip(targets, eligible, states)):
        bit = step * width + target
        if allowed != bool(policy_feasible and raw[bit // 8] & (1 << (bit % 8))):
            raise PlannerError('TRAINING_EPISODE_INVALID', 'Policy label противоречит внешней маске/feasibility')
        if len(state) != 2 * len(STATE_FEATURES) or any(flag not in (0., 1.) for flag in state[1::2]):
            raise PlannerError('TRAINING_EPISODE_INVALID', 'Неверные размеры или missing flags state trace')
    if value['initial_state'] != initial_summary(states[0]):
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Initial state не совпадает с первым состоянием')
    fast = {'duration_s': max((item['start_s'] + item['duration_s'] for item in value['plan']), default=0.)}
    if value['objective_vector_fast'] != fast or value['metrics'].get('duration_s') != fast['duration_s']:
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Быстрые метрики противоречат сохранённому плану')
    simulation = value['simulation']
    if (value['simulation_summary'] is None) != (value['evaluation_ref'] is None):
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Summary оценки требует ссылки на исходный label artifact')
    if (simulation is None) != (value['simulation_success'] is None):
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Отсутствующая симуляция не является success/failure label')
    if simulation is not None and simulation['success'] != value['simulation_success']:
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Simulation success противоречит исходному результату')
    for item in (simulation, value['science_evaluation']):
        if item is not None and (value['evaluation_ref'] is None or item['reference'] != value['evaluation_ref']):
            raise PlannerError('TRAINING_EPISODE_INVALID', 'Физический результат ссылается на другой label artifact')
    if value['science_evaluation'] is not None and simulation is None:
        raise PlannerError('TRAINING_EPISODE_INVALID', 'Научный label требует фактического результата L3')
    from planner.plugins.training.graph_transformer.metrics.label_sources import validate_sources
    validate_sources(value)
    return value
