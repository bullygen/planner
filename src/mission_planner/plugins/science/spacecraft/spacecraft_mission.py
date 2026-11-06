"""L4 spacecraft: раздельная наука Single Dish и фиксированных svlbi сеансов.

Общий SOAP rollout даёт execution masks и орбиту. Изображения рассчитываются
существующим svlbi движком в сохранённом научном контексте каждого сеанса.
Общий произвольный score из completion и качества изображения не строится.
"""

from copy import deepcopy

from mission_planner.app.registry import engine_spec
from mission_planner.domain import (DynamicConstraintFeedback, EngineProfile, Goals, ScenarioSnapshot, ScheduleCandidate,
                                   ScienceEvaluation, SyntheticDataset, TimeWindow, TwinRunResult)
from mission_planner.domain.hierarchy import validate_node
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.domain.routines import routine_execution_context
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest

from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishObservationEngine
from mission_planner.plugins.science.spacecraft.spacecraft import SingleDishScienceEngine
from mission_planner.plugins.science.svlbi import VisibilityObservationEngine
from mission_planner.plugins.science.svlbi import VisibilityScienceEngine
from mission_planner.plugins.science.spacecraft import spacecraft_masks as masks
from mission_planner.plugins.science.spacecraft import spacecraft_programs as programs


def _engine(registry, kind, scenario, default):
    """Расширения выбираются из allowlist; standalone поддерживает стандартные ID."""
    if registry is not None:
        return registry.resolve(kind, scenario)
    if getattr(scenario.profile, kind) != default.spec.plugin_id:
        raise PlannerError('ENGINE_UNAVAILABLE', 'Для выбранного L4 передайте registry в миссионный движок')
    return default


def _single_dish_scenario(scenario):
    """Сохранённый SD профиль не заменяется автоматически стандартным движком."""
    raw = scenario.profile.config.get('single_dish_profile')
    if not raw:
        raise PlannerError('MISSION_SCIENCE_PROFILE_MISSING', 'Укажите исходный single_dish_profile в профиле миссии')
    result = scenario.clone()
    result.profile = raw.clone() if isinstance(raw, EngineProfile) else EngineProfile.from_dict(raw)
    if result.profile.observation == 'mission_observation' or result.profile.science == 'mission_science':
        raise PlannerError('MISSION_SCIENCE_PROFILE_INVALID', 'Миссионный L4 не может делегировать самому себе')
    return result


def session_contexts(schedule):
    """Проверить immutable контекст и соответствие scope всем помеченным целям."""
    contexts = {}
    for placement in schedule.blocks:
        contract = placement.node.contract
        science = contract.science_contract if contract else {}
        if science.get('scenario') != 'svlbi':
            continue
        validate_node(placement.node)
        sid = science['session_id']
        context = science['source_context']
        if sid in contexts or digest(context) != science['source_context_hash']:
            raise PlannerError('FIXED_SESSION_CONTEXT_INVALID', 'Повторный или изменённый научный контекст')
        contexts[sid] = (placement, context)
    tagged = {g.name: g.parameters.get('fixed_session_id') for g in schedule.goals.get_items()
              if g.parameters.get('fixed_session_id') is not None}
    members = {goal: sid for sid, (p, _) in contexts.items() for goal in p.goal_map.values()}
    if tagged != members:
        raise PlannerError('FIXED_SESSION_CONTEXT_INVALID', 'Цели сеансов не совпадают с сохранёнными научными контекстами')
    return contexts


def _view(execution, goal_ids, scenario, *, offset=0., name):
    """L4 представление фактически исполненных команд; новая симуляция не создаётся.

Для svlbi возвращаемся к исходной временной оси: availability станций и science
сохраняют свой смысл. Позиции/скорости берутся только из миссионной телеметрии,
а не из первоначального короткого rollout источника блока.
"""
    goals = Goals(name=name + '-goals')
    for goal in execution.schedule.goals.get_items():
        if goal.name in goal_ids:
            local = goal.clone()
            local.windows = [TimeWindow(name=w.name, start_s=w.start_s - offset, end_s=w.end_s - offset) for w in local.windows]
            binding = local.provenance.get('routine', {})
            if binding.get('compiled_execution_context') == routine_execution_context(scenario):
                local.provenance['routine'] = deepcopy(binding['source_binding'])
            if 'routine_clock_origin_s' in local.parameters:
                local.parameters['routine_clock_origin_s'] -= offset
            goals.add(local)

    def translated(actions):
        result = []
        for action in actions:
            if action.goal_id in goal_ids:
                item = action.clone()
                item.start_s -= offset
                if 'routine_clock_origin_s' in item.parameters:
                    item.parameters['routine_clock_origin_s'] -= offset
                result.append(item)
        return result

    schedule = ScheduleCandidate(name=name, scenario=scenario.clone(), goals=goals,
                                 actions=translated(execution.schedule.actions))
    # Миссионные маски живут на общей оси времени. Исходный контекст блока
    # неизменяем; добавляем только относящиеся к данному представлению события.
    for field in ('observation_failures', 'ground_station_unavailability'):
        local_events = schedule.scenario.config.setdefault(field, [])
        parent_events = execution.schedule.scenario.config.get(field, [])
        if offset or scenario.scenario != execution.schedule.scenario.scenario:
            for event in parent_events:
                shifted = deepcopy(event)
                if 'start_s' in shifted:
                    shifted['start_s'] -= offset
                    shifted['end_s'] -= offset
                if shifted not in local_events:
                    local_events.append(shifted)
    losses = [dict(row, start_s=row['start_s'] - offset, end_s=row['end_s'] - offset)
              for row in masks.execution_losses(execution) if row['action_id'] in {a.name for a in schedule.actions}]
    return TwinRunResult(name=name + '-execution', schedule=schedule, success=execution.success,
        executed_actions=translated(execution.executed_actions), feedback=DynamicConstraintFeedback(name='scope-feedback'),
        final_state={'resources': {'data_loss_intervals': losses}},
        telemetry=[dict(row, time_s=row['time_s'] - offset) for row in execution.telemetry if row.get('table') == 'ephemeris'],
        telemetry_units=deepcopy(execution.telemetry_units),
        fidelity=execution.fidelity, provenance={'parent_execution': execution.name,
                                               'parent_schedule_hash': schedule_hash(execution.schedule)})


class MissionObservationEngine:
    """L4 spacecraft: completion и visibility находятся в отдельных datasets."""

    SCENARIOS = ('spacecraft',)
    IMPLEMENTATION_FILES = {'observation_masks': 'spacecraft_masks.py', 'single_dish': 'spacecraft.py', 'visibility': '../svlbi.py',
                            'batch_order': '../../../scenarios/svlbi_order.py',
                            'program_completion': 'spacecraft_programs.py', 'program_labels': '../../../scenarios/spacecraft/spacecraft_programs.py',
                            'visibility_records': '../svlbi_records.py', 'visibility_geometry': '../svlbi_geometry.py',
                            'station_availability': '../../twin/spacecraft/spacecraft_links.py'}
    observation_assessment = staticmethod(masks.data_assessment)

    def __init__(self, registry=None):
        self.registry = registry
        self.spec = engine_spec(type(self), 'observation', 'mission_observation', fixed_svlbi_sessions=True,
                                observation_assessment=True, hardware_data_masks=True, fault_models=[*masks.KINDS, 'ground_station_unavailable'])

    def exposure_actions(self, schedule):
        """Считать научную экспозицию по контракту режима, исключая калибраторы."""
        shell = TwinRunResult(name='exposure-selection', schedule=schedule, success=False,
                              feedback=DynamicConstraintFeedback(name='no-execution'))
        selected = []
        for _, view, observer in self._scopes(shell):
            selected.extend(observer.exposure_actions(view.schedule))
        return selected

    def validate_data_faults(self, scenario, registry, *, schedule, kinds):
        """Составной L4 объявляет только способности реально выбранных делегатов."""
        scenes = [_single_dish_scenario(scenario)]
        if schedule is not None:
            for placement, context in session_contexts(schedule).values():
                raw = context['scenario']
                scenes.append(raw if isinstance(raw, ScenarioSnapshot) else ScenarioSnapshot.from_dict(raw))
        from mission_planner.plugins.twin.spacecraft.spacecraft_hardware import KINDS as hardware
        for scene in scenes:
            observer = registry.resolve('observation', scene)
            caps = observer.spec.capabilities
            for kind in kinds:
                supported = caps.get('hardware_data_masks') if kind in hardware else kind in caps.get('fault_models', [])
                if not supported or not callable(getattr(observer, 'observation_assessment', None)):
                    raise PlannerError('ENGINE_CAPABILITY_MISSING', 'L4 фиксированного сеанса или Single Dish не поддерживает маску', engine=observer.spec.plugin_id, type=kind)

    def _scopes(self, execution):
        """Изолированные временные оси и сохранённые профили для каждого режима."""
        contexts = session_contexts(execution.schedule)
        sd_goals = {g.name for g in execution.schedule.goals.get_items() if g.parameters.get('fixed_session_id') is None}
        scenario = _single_dish_scenario(execution.schedule.scenario)
        yield None, _view(execution, sd_goals, scenario, name='single-dish-view'), _engine(
            self.registry, 'observation', scenario, SingleDishObservationEngine())
        for sid, (placement, context) in contexts.items():
            raw = context['scenario']
            scenario = raw.clone() if isinstance(raw, ScenarioSnapshot) else ScenarioSnapshot.from_dict(deepcopy(raw))
            from mission_planner.scenarios.svlbi_order import rebind_order
            rebind_order(scenario, placement.goal_map)
            # Сохранённые маски исходного сеанса используют исходные ID.
            # В представлении остаются миссионные ID действий и целей.
            for event in scenario.config.get('observation_failures', []):
                for selector, mapping in (('scan_ids', placement.action_map), ('goal_ids', placement.goal_map)):
                    if selector in event:
                        event[selector] = [mapping.get(key, key) for key in event[selector]]
            view = _view(execution, set(placement.goal_map.values()), scenario,
                         offset=context['epoch_offset_s'], name=sid)
            yield sid, view, _engine(self.registry, 'observation', scenario, VisibilityObservationEngine())

    def generate(self, execution, seed=42):
        """Каждый L4 получает только свои реальные execution masks и свой контекст."""
        require_checked(execution.schedule)
        sd = None
        datasets, assessments = {}, []
        for sid, view, observer in self._scopes(execution):
            if (view.schedule.scenario.config.get('observation_failures') or
                    view.schedule.scenario.config.get('ground_station_unavailability') or masks.execution_losses(view)) and not callable(
                    getattr(observer, 'observation_assessment', None)):
                raise PlannerError('ENGINE_CAPABILITY_MISSING', 'Для применения масок составному L4 нужен observation_assessment каждого делегата')
            data = observer.generate(view, seed)
            hook = getattr(observer, 'observation_assessment', None)
            assessments.append(hook(view, data) if callable(hook) else None)
            if sid is None:
                sd = data
                continue
            data.provenance.update(parent_execution=execution.name, session_id=sid,
                                   parent_schedule_hash=schedule_hash(execution.schedule))
            datasets[sid] = data.to_dict()
        records = [dict(r, science_context='single_dish') for r in sd.records]
        records += [dict(r, science_context=sid) for sid, data in datasets.items() for r in data['records']]
        return SyntheticDataset(name='mission-data-' + execution.name, scenario=execution.schedule.scenario.clone(),
            schedule_hash=schedule_hash(execution.schedule), records=records,
            arrays={'single_dish': sd.to_dict(), 'svlbi_sessions': datasets}, fidelity='mixed_single_dish_and_visibility',
            provenance={'engine': self.spec.clone(), 'seed': seed, 'parent_execution': execution.name,
                        'observation_assessment': None if any(a is None for a in assessments) else {
                            'success': False if any(a['success'] is False for a in assessments) else
                                       None if any(a['success'] is None for a in assessments) else True,
                            'usable_exposure_s': sum(a['usable_exposure_s'] for a in assessments)}})


class MissionScienceEngine:
    """Сводка сохраняет единицы/смысл каждой метрики; изображения не усредняются."""

    SCENARIOS = ('spacecraft',)
    IMPLEMENTATION_FILES = {'single_dish': 'spacecraft.py', 'visibility': '../svlbi.py',
                            'program_completion': 'spacecraft_programs.py', 'program_labels': '../../../scenarios/spacecraft/spacecraft_programs.py',
                            'visibility_fidelity': '../svlbi_image_metrics.py', 'label_sources': '../label_sources.py'}

    def __init__(self, registry=None):
        self.registry = registry
        self.spec = engine_spec(type(self), 'science', 'mission_science', fixed_svlbi_sessions=True)

    def infer(self, dataset):
        """Single Dish metrics остаются прежними, svlbi имеет отдельный namespace."""
        def restored(raw):
            return raw if isinstance(raw, SyntheticDataset) else SyntheticDataset.from_dict(raw)
        sd_data = restored(dataset.arrays['single_dish'])
        sd = _engine(self.registry, 'science', sd_data.scenario, SingleDishScienceEngine()).infer(sd_data)
        sessions, metrics = {}, deepcopy(sd.metrics)
        metric_units = deepcopy(sd.metric_units)
        applicability = ['Single Dish: ' + item for item in sd.applicability]
        for sid, raw in dataset.arrays['svlbi_sessions'].items():
            data = restored(raw)
            evaluated = _engine(self.registry, 'science', data.scenario, VisibilityScienceEngine()).infer(data)
            sessions[sid] = evaluated.to_dict()
            applicability.extend(sid + ': ' + item for item in evaluated.applicability)
            for key, value in evaluated.metrics.items():
                metrics[f'svlbi:{sid}:{key}'] = value
            metric_units.update({f'svlbi:{sid}:{key}': unit for key, unit in evaluated.metric_units.items()})
        # Training §20: mixed fidelity не подменяет fidelity каждого дочернего результата.
        labels = deepcopy(sd.provenance.get('training_labels', {'metrics': {}, 'information': {}, 'quality': {}}))
        for group in ('information', 'quality'):
            labels[group] = {key: {**item, 'path': ['inference', 'single_dish', *item['path']]}
                             for key, item in labels[group].items()}
        for sid, result in sessions.items():
            child = result['provenance'].get('training_labels', {'metrics': {}, 'information': {}, 'quality': {}})
            labels['metrics'].update({f'svlbi:{sid}:{key}': deepcopy(item) for key, item in child['metrics'].items()})
            for group in ('information', 'quality'):
                labels[group].update({f'svlbi:{sid}:{key}': {**deepcopy(item),
                    'path': ['inference', 'svlbi_sessions', sid, *item['path']]} for key, item in child[group].items()})
        result = ScienceEvaluation(name='mission-science-' + dataset.name, metrics=metrics,
            metric_units=metric_units,
            inference={'single_dish': sd.to_dict(), 'svlbi_sessions': sessions}, fidelity='mixed_single_dish_and_visibility',
            provenance={'engine': self.spec.clone(), 'schedule_hash': dataset.schedule_hash, 'training_labels': labels},
            applicability=applicability)
        # Категории охватывают все дочерние программы, изображения сохраняют свой namespace.
        reports = [sd.provenance.get('program_completion')]
        reports.extend(child['provenance'].get('program_completion') for child in sessions.values())
        for key in programs.METRICS:
            result.metrics.pop(key, None)
            result.metric_units.pop(key, None)
            labels['metrics'].pop(key, None)
        if all(report is not None for report in reports):
            goals, fractions = [], {}
            for report in reports:
                goals.extend(report['goals'])
                fractions.update(report['fractions'])
            programs.attach(result, {'goals': goals, 'fractions': fractions})
            for key in programs.METRICS:
                labels['metrics'][key] = {'producer': 'mission.program_completion', 'quantity': key,
                    'unit': '1', 'fidelity': result.fidelity, 'label_kind': 'fast_estimate'}
        result.provenance['training_labels'] = labels
        return result
