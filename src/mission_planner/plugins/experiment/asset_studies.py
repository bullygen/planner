"""Independent asset state models with joint admission of shared resources.

An asset retains its own intent, L3 initial state and L4 profile. Shared bookings
are checked before execution; this is not a joint scheduling optimizer and does
not infer station identity from coordinates or merge different science metrics.
"""

import json
from copy import deepcopy
from datetime import datetime
from typing import ClassVar

from mission_planner.domain import Action, DataProduct, ExperimentIntent, ScheduleCandidate
from mission_planner.domain.concurrent_resources import ConcurrentResources
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.operations.workflow import configured_science
from mission_planner.physics.units import convert_value, physical_unit
from mission_planner.plugins.experiment.intent_experiment import science_check
from mission_planner.plugins.scheduler.shared_contacts import coordinate_contacts, validate_planning
from mission_planner.plugins.science_channels import channel_engines, read_channel_result, validate_channels
from mission_planner.plugins.twin.spacecraft.spacecraft_transition import native_evidence
from mission_planner.ports.operation import object_schema
from mission_planner.ports.runtime_budget import memory_budget_bytes
from mission_planner.ports.tasks import ScenarioTask
from mission_planner.storage.local_project_store import digest

FORMAT = 'asset-study-1.0'
RESULT = 'asset-study-result-1.0'
SCOPES = {'structural', 'model_feasible', 'SOAP_dynamic', 'science_evaluated'}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def validate_study(value):
    """Validate immutable snapshots, common time origin and explicit sharing units."""
    try:
        size = len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode())
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError('ASSET_STUDY_INVALID', 'Нужны конечные JSON данные исследования') from error
    limit = memory_budget_bytes() or 256 * 1024**2
    if size * 12 > limit:
        raise PlannerError('SCIENCE_MEMORY_BUDGET', 'Снимки аппаратов превышают бюджет подготовки', estimated_bytes=size * 12, limit_bytes=limit)
    required = {'schema_version', 'study_id', 'assets', 'shared_resources', 'required_scopes', 'assumptions'}
    if (not isinstance(value, dict) or not required <= set(value) or set(value) - required - {'planning'}
            or value['schema_version'] != FORMAT or not _text(value['study_id'])
            or not isinstance(value['assets'], list) or len(value['assets']) < 2
            or not isinstance(value['shared_resources'], dict)
            or not isinstance(value['required_scopes'], list) or not value['required_scopes']
            or any(not isinstance(scope, str) or scope not in SCOPES for scope in value['required_scopes'])
            or len(value['required_scopes']) != len(set(value['required_scopes']))
            or not isinstance(value['assumptions'], list) or not value['assumptions']
            or any(not _text(row) for row in value['assumptions'])):
        raise PlannerError('ASSET_STUDY_INVALID', 'Нужны study_id, минимум два assets, общие ресурсы, scopes и допущения')
    ConcurrentResources({'concurrent_actions': {'resource_limits': value['shared_resources'], 'compatible_pairs': []}})
    for limit in value['shared_resources'].values():
        physical_unit(limit['unit'])
    seen, clock, intents = set(), None, []
    for asset in value['assets']:
        fields = {'asset_id', 'role', 'intent', 'shared_bindings'}
        if (not isinstance(asset, dict) or not fields <= set(asset) or set(asset) - fields - {'analysis_channels'}
                or not _text(asset['asset_id']) or asset['asset_id'] in seen or not _text(asset['role'])
                or not isinstance(asset['intent'], dict) or not isinstance(asset['shared_bindings'], dict)
                or any(not _text(local) or not isinstance(shared, str) or shared not in value['shared_resources']
                       for local, shared in asset['shared_bindings'].items())):
            raise PlannerError('ASSET_STUDY_INVALID', 'Нужны уникальные asset_id, роль, intent и явные привязки общих ресурсов')
        seen.add(asset['asset_id'])
        intent = ExperimentIntent.from_dict(asset['intent'])
        if 'analysis_channels' in asset:
            validate_channels(asset['analysis_channels'], primary=intent.scenario.profile)
        when = (datetime.fromisoformat(intent.scenario.epoch_utc), intent.scenario.horizon_s)
        if clock is not None and when != clock:
            raise PlannerError('ASSET_CLOCK_MISMATCH', 'Общее исследование требует одной эпохи и одного горизонта')
        clock = when
        declared = {name for goal in intent.goals.get_items() for name in goal.resources}
        declared.update(intent.scenario.config.get('concurrent_actions', {}).get('resource_limits', {}))
        if set(asset['shared_bindings']) - declared:
            raise PlannerError('ASSET_RESOURCE_MISSING', 'Привязка ссылается на необъявленный локальный ресурс', asset_id=asset['asset_id'])
        intents.append(intent)
    validate_planning(value.get('planning', {'method': 'independent'}), value['assets'], intents)
    return intents


def study_product(*, study_id, assets, shared_resources, required_scopes, assumptions, planning=None):
    """Freeze caller-supplied asset intents; no state, capacity or cadence defaults."""
    if not isinstance(required_scopes, (list, tuple)) or not isinstance(assumptions, (list, tuple)):
        raise PlannerError('ASSET_STUDY_INVALID', 'Scopes и допущения задаются списками')
    value = {'schema_version': FORMAT, 'study_id': study_id, 'assets': deepcopy(assets),
             'shared_resources': deepcopy(shared_resources), 'required_scopes': list(required_scopes),
             'assumptions': list(assumptions), 'planning': deepcopy(planning) if planning is not None else {'method': 'independent'}}
    validate_study(value)
    return DataProduct(name='asset-study-' + digest(value)[:20], format_id=FORMAT, data=value,
        data_schema={'type': 'object', 'required': list(value)},
        provenance={'study_hash': digest(value), 'hardware_certified': False,
                    'coupling_model': 'independent_state_models_and_explicit_shared_resource_capacity'})


def read_study(product):
    if not isinstance(product, DataProduct) or product.format_id != FORMAT:
        raise PlannerError('ASSET_STUDY_INVALID', 'Нужен сохранённый asset-study')
    value = product.to_dict()['data']
    if product.provenance.get('study_hash') != digest(value):
        raise PlannerError('ASSET_STUDY_CHANGED', 'Снимки исследования изменились после сохранения')
    return value, validate_study(value)


def read_asset_result(product):
    if not isinstance(product, DataProduct) or product.format_id != RESULT:
        raise PlannerError('ASSET_RESULT_INVALID', 'Нужен сохранённый результат исследования объектов')
    value = product.to_dict()['data']
    if value.get('schema_version') != RESULT or product.provenance.get('result_hash') != digest(value):
        raise PlannerError('ASSET_RESULT_CHANGED', 'Результат исследования изменился после сохранения')
    return value


def shared_bookings(value, schedules, *, control_check=None):
    """Project actual bookings to common resources, preserving half-open intervals."""
    bookings, references = [], {}
    for asset, plan in zip(value['assets'], schedules, strict=True):
        local = ConcurrentResources(plan.scenario.config)
        for action in plan.actions:
            if control_check is not None:
                control_check()
            demands = local.demands(action)
            projected = {}
            for resource, shared in asset['shared_bindings'].items():
                if resource not in demands:
                    continue
                amount = convert_value(demands[resource], local.limits.get(resource, {}).get('unit', '1'),
                                       value['shared_resources'][shared]['unit'], field=shared)
                projected[shared] = projected.get(shared, 0.) + amount
            if not projected:
                continue
            name = 'booking-' + str(len(bookings))
            references[name] = {'asset_id': asset['asset_id'], 'action_id': action.name, 'goal_id': action.goal_id}
            bookings.append(Action(name=name, goal_id=name, target_id=asset['asset_id'], kind='shared_booking',
                start_s=action.start_s, duration_s=action.duration_s, resources=list(projected),
                parameters={'resource_demands': projected}))
    return bookings, references


def shared_resource_check(value, schedules, *, control_check=None):
    bookings, references = shared_bookings(value, schedules, control_check=control_check)
    policy = ConcurrentResources({'concurrent_actions': {'resource_limits': value['shared_resources'],
        'compatible_pairs': [['shared_booking', 'shared_booking']]}})
    violations = [row.to_dict() for row in policy.violations(bookings)]
    return {'status': 'INVALID' if violations else 'VALID', 'violations': violations, 'booking_sources': references,
            'scope': 'declared bindings and resource capacities/availability; no automatic identity inference or joint optimization'}


def _control(planner):
    check = planner.control if callable(planner.control) else getattr(planner.control, 'check', None)
    if check is not None:
        check()


class CreateAssetStudy(ScenarioTask):
    """Зафиксировать независимые задачи объектов и совместно используемые ресурсы."""

    TASK = 'create_asset_study'
    PARAMETERS_SCHEMA = object_schema({'study_id': {'type': 'string'}, 'assets': {'type': 'array'},
        'shared_resources': {'type': 'object'}, 'required_scopes': {'type': 'array'},
        'assumptions': {'type': 'array'}, 'planning': {'type': 'object'}},
        required=('study_id', 'assets', 'shared_resources', 'required_scopes', 'assumptions'), error_code='ASSET_STUDY_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (FORMAT,)

    def run_missionproject(self, obj, attributes):
        required = {'study_id', 'assets', 'shared_resources', 'required_scopes', 'assumptions'}
        if not required <= set(attributes) or set(attributes) - required - {'planning'} or not isinstance(attributes['assets'], list):
            raise PlannerError('ASSET_STUDY_INVALID', 'Передайте полное определение исследования')
        assets = []
        for row in attributes['assets']:
            _control(self.planner)
            fields = {'asset_id', 'role', 'intent_name', 'shared_bindings'}
            if not isinstance(row, dict) or not fields <= set(row) or set(row) - fields - {'analysis_channels'} or not _text(row['intent_name']):
                raise PlannerError('ASSET_STUDY_INVALID', 'Каждый объект требует intent_name и общие привязки')
            intent = self.planner.materialize(self.planner.project.get_item(row['intent_name']))
            if not isinstance(intent, ExperimentIntent):
                raise PlannerError('ASSET_STUDY_INVALID', 'intent_name должен ссылаться на ExperimentIntent')
            assets.append({key: deepcopy(row[key]) for key in ('asset_id', 'role', 'shared_bindings')} | {'intent': intent.to_dict()})
            if 'analysis_channels' in row:
                assets[-1]['analysis_channels'] = deepcopy(row['analysis_channels'])
        return self.keep(study_product(**(attributes | {'assets': assets})))


class EvaluateAssetStudy(ScenarioTask):
    """Планы → совместный допуск → отдельные L3/L4; результаты не усредняются."""

    TASK = 'evaluate_asset_study'
    PARAMETERS_SCHEMA = object_schema(error_code='ASSET_STUDY_INVALID')
    RESULT_TYPES = (DataProduct,)
    RESULT_FORMATS = (RESULT,)
    PUBLICATION_TYPES = (ExperimentIntent, ScheduleCandidate)
    INPUT_FORMATS: ClassVar = {'dataproduct': (FORMAT,)}

    def _scope_plan(self, plan, context):
        """Equal numerical inputs may belong to different physical/model assets."""
        plan = plan.clone()
        plan.provenance['asset_study_context'] = deepcopy(context)
        return self.planner.materialize(self.keep(plan))

    def run_dataproduct(self, obj, attributes):
        if attributes:
            raise PlannerError('ASSET_STUDY_INVALID', 'Все входы зафиксированы в asset-study')
        _control(self.planner)
        obj = self.planner.materialize(obj)
        value, intents = read_study(obj)
        science_enabled = set()
        for asset, intent in zip(value['assets'], intents, strict=True):
            if 'analysis_channels' in asset:
                channel_engines(self.planner.registry, intent.scenario, asset['analysis_channels'])
                science_enabled.add(asset['asset_id'])
            else:
                _, estimator = configured_science(self.planner.registry, intent.scenario)
                if estimator is not None:
                    science_enabled.add(asset['asset_id'])
        schedules, rows = [], []
        for asset, intent in zip(value['assets'], intents, strict=True):
            _control(self.planner)
            context = {'study_hash': obj.provenance['study_hash'], 'asset_id': asset['asset_id'],
                       'source_intent_hash': digest(asset['intent'])}
            intent.provenance['asset_study_context'] = context
            intent.name = 'asset-intent-' + digest({'study': obj.provenance['study_hash'], 'asset': asset['asset_id']})[:20]
            saved = self.keep(intent)
            plan = self.planner.materialize(self.planner.schedule(saved))
            plan = self._scope_plan(plan, context)
            schedules.append(plan)
            try:
                require_checked(plan)
                structural = 'VALID'
            except PlannerError:
                structural = 'INVALID' if plan.status == 'INFEASIBLE' and not any(v.severity == 'unknown' for v in plan.violations) else 'UNKNOWN'
            rows.append({'asset_id': asset['asset_id'], 'role': asset['role'], 'intent_name': saved.name,
                'source_intent_hash': digest(asset['intent']), 'schedule_name': plan.name, 'schedule_hash': schedule_hash(plan),
                'status': structural, 'checks': {'structural': {'status': structural, 'source_ref': 'schedule:' + plan.name}},
                'verified_scopes': ['structural'] if structural == 'VALID' else [],
                'execution_name': None, 'dataset_name': None, 'science_name': None, 'metrics': {}, 'metric_units': {}})
        policy = value.get('planning', {'method': 'independent'})
        planning = {'method': policy['method'], 'status': 'VALID', 'placements': [], 'candidate_checks': 0,
                    'scope': 'independent local planning; shared resource admission follows'}
        if policy['method'] == 'shared_contact_greedy':
            if all(row['status'] == 'VALID' for row in rows):
                bookings, sources = shared_bookings(value, schedules, control_check=lambda: _control(self.planner))
                replacements, planning = coordinate_contacts(value, intents, schedules, bookings, sources,
                                                             control_check=lambda: _control(self.planner))
                if replacements is not None:
                    for index, (row, intent) in enumerate(zip(rows, replacements, strict=True)):
                        _control(self.planner)
                        intent.name += '-coordinated'
                        saved = self.keep(intent)
                        plan = self.planner.materialize(self.planner.schedule(saved))
                        plan = self._scope_plan(plan, intent.provenance['asset_study_context'])
                        row.update(initial_schedule_name=row['schedule_name'], initial_schedule_hash=row['schedule_hash'],
                                   intent_name=saved.name, schedule_name=plan.name, schedule_hash=schedule_hash(plan))
                        try:
                            require_checked(plan)
                            status = 'VALID'
                        except PlannerError:
                            status = 'INVALID' if plan.status == 'INFEASIBLE' and not any(v.severity == 'unknown' for v in plan.violations) else 'UNKNOWN'
                        row.update(status=status, verified_scopes=['structural'] if status == 'VALID' else [])
                        row['checks']['structural'] = {'status': status, 'source_ref': 'schedule:' + plan.name}
                        schedules[index] = plan; intents[index] = intent
                    for placement in planning['placements']:
                        index = next(i for i, asset in enumerate(value['assets']) if asset['asset_id'] == placement['asset_id'])
                        actions = [action for action in schedules[index].actions if action.goal_id == placement['goal_id']]
                        if (len(actions) != 1 or actions[0].start_s != placement['start_s']
                                or actions[0].duration_s != placement['duration_s']):
                            planning.update(status='UNKNOWN', failure_reason='chosen_contact_changed_by_local_planner')
            else:
                planning.update(status='UNKNOWN', failure_reason='initial_local_plan_unavailable')
        shared = shared_resource_check(value, schedules, control_check=lambda: _control(self.planner))
        admitted = planning['status'] == 'VALID' and shared['status'] == 'VALID' and all(row['status'] == 'VALID' for row in rows)
        for row in rows:
            row['phase'] = 'planned'
            row['missing_scopes'] = sorted(set(value['required_scopes']) - set(row['verified_scopes']))
            if not admitted and row['status'] == 'VALID':
                row['status'] = 'UNKNOWN'
                row['checks']['execution'] = {'status': 'NOT_AVAILABLE', 'reason': 'study_not_admitted'}
        if admitted:
            for asset, row, intent, plan in zip(value['assets'], rows, intents, schedules, strict=True):
                _control(self.planner)
                execution = self.planner.materialize(self.planner.simulate(plan, seed=intent.seed))
                row['execution_name'] = execution.name
                row['phase'] = 'evaluated'
                row['checks']['dynamics'] = {'status': 'VALID' if execution.success else 'UNKNOWN', 'source_ref': 'execution:' + execution.name}
                if execution.success:
                    row['verified_scopes'].append('model_feasible')
                native = native_evidence(execution)
                if native['status'] == 'SUCCESS' and native['binary_hash'] and native['inputs_unchanged']:
                    row['verified_scopes'].append('SOAP_dynamic')
                    row['checks']['SOAP_dynamic'] = {'status': 'VALID', 'source_ref': native['artifacts']['provenance']}
                science = None
                channel_result = None
                eligibility = None
                if execution.success and asset['asset_id'] in science_enabled:
                    if 'analysis_channels' in asset:
                        channel_product = self.planner.run_task(execution, task='analyze_execution_channels',
                            channels=asset['analysis_channels'], seed=intent.seed)
                        channel_result = read_channel_result(self.planner.materialize(channel_product))
                        primary = channel_result['channels'][0]
                        science = self.planner.materialize(self.planner.project.get_item(primary['science_name']))
                        row.update(dataset_name=primary['dataset_name'], science_name=primary['science_name'],
                            metrics=deepcopy(primary['metrics']), metric_units=deepcopy(primary['metric_units']),
                            analysis_result_name=channel_product.name, analysis_channels=channel_result['channels'])
                    else:
                        data = self.planner.materialize(self.planner.synthesize(execution, seed=intent.seed))
                        science = self.planner.materialize(self.planner.infer(data))
                        estimator = self.engine('science', data.scenario)
                        eligibility = getattr(estimator, 'evaluation_status', lambda scenario, result: {})(data.scenario, science)
                        row.update(dataset_name=data.name, science_name=science.name,
                                   metrics=deepcopy(science.metrics), metric_units=deepcopy(science.metric_units))
                    if science.fidelity not in ('proxy', 'workflow_placeholder'):
                        row['verified_scopes'].append('science_evaluated')
                if asset['asset_id'] in science_enabled or 'science_evaluated' in value['required_scopes']:
                    row['checks']['science'] = ({'status': channel_result['status'], 'source_ref': 'analysis:' + row['analysis_result_name']}
                        if channel_result else science_check(science, 'science:' + row['science_name'] if science else 'execution:' + execution.name,
                                                            evaluation_status=eligibility))
                row['missing_scopes'] = sorted(set(value['required_scopes']) - set(row['verified_scopes']))
                outcomes = [check['status'] for check in row['checks'].values()]
                row['status'] = ('INVALID' if 'INVALID' in outcomes else
                    'VALID' if all(status == 'VALID' for status in outcomes) and not row['missing_scopes'] else 'UNKNOWN')
                if self.planner.progress:
                    self.planner.progress({'asset_id': row['asset_id'], 'asset_status': row['status']})
        statuses = [row['status'] for row in rows] + [shared['status']]
        report = {'schema_version': RESULT, 'study_hash': obj.provenance['study_hash'], 'study_name': obj.name,
            'status': ('UNKNOWN' if planning['status'] != 'VALID' else
                       'INVALID' if 'INVALID' in statuses else 'VALID' if all(status == 'VALID' for status in statuses) else 'UNKNOWN'),
            'execution_admitted': admitted, 'assets': rows, 'shared_resources': shared, 'planning': planning,
            'required_scopes': value['required_scopes'], 'assumptions': value['assumptions'],
            'scope': 'declared planning policy and joint resource admission; no aggregate science score or global optimality claim',
            'research_conclusion_supported': False, 'hardware_certified': False}
        return self.keep(DataProduct(name='asset-study-result', format_id=RESULT, data=report,
            data_schema={'type': 'object', 'required': list(report)}, provenance={'result_hash': digest(report)}))


TASKS = (CreateAssetStudy, EvaluateAssetStudy)
