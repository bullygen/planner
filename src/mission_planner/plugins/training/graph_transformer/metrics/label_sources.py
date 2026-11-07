"""Training §§20–21: источник каждого target, отдельно от стоимости вычисления.

L3 означает результат выбранного twin, а не автоматически native SOAP.
Fidelity L4 сохраняется буквально: proxy не становится подтверждённой наукой.
"""

from collections import Counter
from copy import deepcopy

from mission_planner.errors import PlannerError


def source(tier, stage, field, fidelity, unit=None):
    """Семантика label; версии и артефакты находятся в исходном evaluation_ref."""
    return {'tier': tier, 'stage': stage, 'field': field, 'fidelity': fidelity, 'unit': unit}


def episode_sources(episode):
    """Выводится из явного контракта результата, не из числовых значений метрик."""
    from mission_planner.plugins.training.graph_transformer.metrics.physical_labels import validate_sources
    origins = (validate_sources(episode['simulation'].get('label_sources'), episode['simulation']['final_state'])
               if episode['simulation'] is not None else None)
    from mission_planner.plugins.training.graph_transformer.metrics.science_labels import metric_sources
    science_sources = (metric_sources(episode['science_evaluation'].get('label_sources'))
                       if episode['science_evaluation'] is not None else None)
    result = {'p_structural_feasible': source('fast', 'L2', 'checked_plan.status', 'structural', '1')}
    if any(episode['policy_eligible']):
        result['policy'] = source('teacher', 'L2', 'teacher_actions', episode['provenance']['label_scope'])
    if episode['simulation_success'] is not None:
        result['p_simulation_success'] = source('expensive', 'L3', 'twin.success', 'twin_contract', '1')
    for name in episode['metrics']:
        if name == 'duration_s':
            result[name] = source('fast', 'L2', 'plan.end_s', 'scheduled', 's')
        elif name.startswith('resource:'):
            if episode['simulation'] is None:
                raise PlannerError('LABEL_SOURCE_INVALID', 'Состояние twin требует фактического результата L3', head=name)
            descriptor = origins['state'].get(name.removeprefix('resource:'))
            if descriptor is None:
                raise PlannerError('LABEL_SOURCE_MISSING', 'Физическая метка не объявлена исполнителем L3', head=name)
            from mission_planner.plugins.twin.label_sources import field_name, field_value
            if episode['metrics'][name] != field_value(episode['simulation']['final_state'], descriptor['path']):
                raise PlannerError('LABEL_SOURCE_INVALID', 'Физическая метка не совпадает с исходным отсчётом', head=name)
            result[name] = source('expensive', 'L3', 'physical_outcome.' + field_name(descriptor['path']),
                                  descriptor['fidelity'], descriptor['unit'])
            result[name]['origin'] = deepcopy(descriptor)
        elif name.startswith('objective:'):
            definition = episode['objective_definitions'].get(name, {})
            kind, metric = definition.get('source'), definition.get('metric')
            if not metric or kind not in ('planning', 'execution', 'telemetry', 'science', 'robustness'):
                raise PlannerError('LABEL_SOURCE_INVALID', 'Objective требует явного определения источника', head=name)
            if kind == 'science' and episode['science_evaluation'] is None:
                raise PlannerError('LABEL_SOURCE_INVALID', 'Science target требует результата L4', head=name)
            if kind in ('execution', 'telemetry') and episode['simulation'] is None:
                raise PlannerError('LABEL_SOURCE_INVALID', 'Execution target требует результата L3', head=name)
            if kind == 'robustness' and not episode.get('robustness_ref'):
                raise PlannerError('LABEL_SOURCE_INVALID', 'Robustness target требует сохранённого assessment', head=name)
            stage = {'planning': 'L2', 'execution': 'L3', 'telemetry': 'L3', 'science': 'L4', 'robustness': 'assessment'}[kind]
            fidelity = (episode['science_evaluation']['fidelity'] if kind == 'science' else
                        'planned' if kind == 'planning' else 'assessment_contract' if kind == 'robustness' else 'twin_contract')
            result[name] = source('fast' if kind == 'planning' else 'expensive', stage, kind + '.' + metric, fidelity, definition.get('unit'))
            result[name]['definition'] = deepcopy(definition)
            if kind == 'science':
                descriptor = science_sources.get(metric)
                if descriptor is None:
                    raise PlannerError('LABEL_SOURCE_MISSING', 'Научная цель не имеет явного producer', head=name)
                from mission_planner.physics.units import convert_value
                values = episode['science_evaluation'].get('metric_values', {})
                if (not isinstance(values, dict) or type(values.get(metric)) not in (int, float)
                        or convert_value(values[metric], descriptor['unit'], definition.get('unit'), field=metric) != episode['metrics'][name]):
                    raise PlannerError('LABEL_SOURCE_INVALID', 'Научная метка не совпадает с результатом L4', head=name)
                result[name]['fidelity'] = descriptor['fidelity']
                result[name]['label_kind'] = descriptor['label_kind']
                result[name]['origin'] = {key: value for key, value in descriptor.items() if key != 'label_kind'}
            if kind in ('execution', 'telemetry'):
                descriptor = origins[kind].get(metric)
                if descriptor is None:
                    raise PlannerError('LABEL_SOURCE_MISSING', 'Метрика L3 не имеет явного producer', head=name)
                from mission_planner.physics.units import metric_converter
                metric_converter(descriptor['unit'], definition.get('unit'), field=metric)
                result[name]['fidelity'] = descriptor['fidelity']
                result[name]['origin'] = deepcopy(descriptor)
        else:
            raise PlannerError('LABEL_SOURCE_INVALID', 'Неизвестный target не получает вымышленный источник', head=name)
    return result


def require_physical_origin(head, descriptor):
    """Manifest/model требуют явный producer физических и научных целей."""
    if descriptor.get('definition', {}).get('source') == 'science':
        from mission_planner.plugins.training.graph_transformer.metrics.science_labels import metric_sources
        origin = descriptor.get('origin', {})
        metric_sources({head: {**origin, 'label_kind': descriptor.get('label_kind')}})
        if (descriptor['stage'] != 'L4' or descriptor['tier'] != 'expensive'
                or descriptor['fidelity'] != origin['fidelity']):
            raise PlannerError('LABEL_SOURCE_INVALID', 'Неверный паспорт science head', head=head)
        from mission_planner.physics.units import metric_converter
        metric_converter(origin['unit'], descriptor['unit'], field=head)
        return
    physical = head.startswith('resource:')
    if not physical and descriptor.get('definition', {}).get('source') not in ('execution', 'telemetry'):
        return
    origin = descriptor.get('origin')
    keys = {'producer', 'quantity', 'unit', 'fidelity'} | ({'path'} if physical else set())
    if (not isinstance(origin, dict) or set(origin) != keys or any(
            not isinstance(origin.get(key), str) or not origin[key] for key in keys - {'path'})
            or descriptor['fidelity'] != origin.get('fidelity')
            or descriptor['stage'] != 'L3' or descriptor['tier'] != 'expensive'):
        raise PlannerError('LABEL_SOURCE_MISSING', 'Нужен согласованный физический producer каждой головы', head=head)
    from mission_planner.physics.units import metric_converter
    metric_converter(origin['unit'], descriptor['unit'], field=head)
    if physical:
        from mission_planner.plugins.twin.label_sources import field_name
        path = origin['path']
        if (not isinstance(path, list) or not path or any(
                not (isinstance(key, str) and key or type(key) is int and key >= 0) for key in path)
                or descriptor['field'] != 'physical_outcome.' + field_name(path)
                or descriptor['unit'] != origin['unit']):
            raise PlannerError('LABEL_SOURCE_INVALID', 'Путь или единица physical head не соответствуют producer', head=head)


def label_groups(episode):
    """Явные быстрые поля и ссылки на дорогие результаты без копий телеметрии."""
    fast = {name.removeprefix('objective:'): value for name, value in episode['metrics'].items()
            if name.startswith('objective:') and episode['label_sources'][name]['tier'] == 'fast'}
    return {'fast_labels': {'l2_feasible': episode['structural_feasible'], 'constraint_score': None,
                'estimated_duration': episode['metrics']['duration_s'], 'estimated_objectives': fast},
            'expensive_labels': {'simulation_success': episode['simulation_success'],
                'physical_outcome': ({'reference': episode['evaluation_ref'], 'field': 'physical_outcome'}
                                     if episode['simulation'] is not None else None),
                'robustness': episode.get('robustness_ref'), 'l4_science': episode['science_evaluation']}}


def validate_sources(episode, manifest=None):
    """Fast/expensive и proxy/full нельзя подменить до выделения tensors."""
    if episode.get('label_sources') != episode_sources(episode):
        raise PlannerError('LABEL_SOURCE_INVALID', 'Источники targets не соответствуют сохранённым результатам')
    if any(episode.get(key) != value for key, value in label_groups(episode).items()):
        raise PlannerError('LABEL_SOURCE_INVALID', 'Fast/expensive labels противоречат исходным полям')
    if manifest is not None:
        for head, origin in episode['label_sources'].items():
            entry = manifest.get('head_label_sources', {}).get(head)
            if entry is None or entry['source'] != origin or not entry['counts'].get(episode['split']):
                raise PlannerError('LABEL_SOURCE_MISMATCH', 'Источник episode отсутствует в паспорте датасета', head=head)


def add_sources(target, episode):
    """Разные версии исполнителя допустимы; разный смысл одной головы — нет."""
    for head, origin in episode['label_sources'].items():
        entry = target.setdefault(head, {'source': deepcopy(origin), 'counts': {}})
        if entry['source'] != origin:
            raise PlannerError('LABEL_SOURCE_CONFLICT', 'Одна голова смешивает разные источники/fidelity; разделите цели', head=head)
        split = episode['split']
        entry['counts'][split] = entry['counts'].get(split, 0) + 1


def merge_sources(first, second):
    result = deepcopy(first)
    for head, entry in second.items():
        if head in result and result[head]['source'] != entry['source']:
            raise PlannerError('LABEL_SOURCE_CONFLICT', 'Delta меняет источник/fidelity обучаемой головы', head=head)
        if head in result:
            result[head]['counts'] = dict(Counter(result[head]['counts']) + Counter(entry['counts']))
        else:
            result[head] = deepcopy(entry)
    return result


def model_sources(manifest, heads, stages, usage):
    """Зафиксировать использованные sources; head без train labels не обучен."""
    stages = {item['name'] for item in stages}
    result = {}
    for head in ('policy', 'p_structural_feasible', 'p_simulation_success', *heads):
        entry = manifest['head_label_sources'].get(head)
        stage = 'gds_imitation_pretrain' if head == 'policy' else 'simulator_value_training'
        count = entry['counts'].get('train', 0) if entry is not None else 0
        events = usage.get(head, 0)
        if type(events) is not int or events < 0 or (events and (stage not in stages or count == 0)):
            raise PlannerError('MODEL_LABEL_SOURCE_INVALID', 'Обучение головы не подтверждается стадией и train labels', head=head)
        trained = events > 0
        result[head] = {'trained': trained, 'label_source': deepcopy(entry['source']) if trained else None,
                        'train_label_count': events}
    if set(usage) - result.keys():
        raise PlannerError('MODEL_LABEL_SOURCE_INVALID', 'Учебный журнал содержит неизвестные головы')
    return result


def trained_usage(history, selected_epoch):
    """Только train updates до выбранного checkpoint, без будущих эпох/validation."""
    if not any(epoch.get('epoch') == selected_epoch for epoch in history):
        raise PlannerError('MODEL_LABEL_SOURCE_MISSING', 'Выбранная эпоха отсутствует в истории обучения')
    counts = Counter()
    for epoch in history:
        if epoch['epoch'] <= selected_epoch:
            if 'label_counts' not in epoch['train']:
                raise PlannerError('MODEL_LABEL_SOURCE_MISSING', 'В истории checkpoint нет фактически использованных labels')
            used = epoch['train']['label_counts']
            if not isinstance(used, dict) or any(type(count) is not int or count < 0 for count in used.values()):
                raise PlannerError('MODEL_LABEL_SOURCE_INVALID', 'Счётчики использованных labels должны быть неотрицательными целыми')
            counts.update(used)
    return dict(counts)
