"""Common research family for existing ExperimentIntent -> evaluate pipelines.

Methods select an installed scheduler and its explicit GDS settings; the physical
scenario, goals and L3/L4 models remain the frozen case input. Other families can
register different trusted executors without modifying the worker or MSB core.
"""

import json
from copy import deepcopy

from mission_planner.domain import ExperimentIntent
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.storage.local_project_store import digest


def science_check(science, source_ref, *, evaluation_status=None):
    """Preserve an estimator's explicit outcome separately from process success.

Legacy estimators without an outcome field retain their rank/fidelity contract.
A declared but unrecognized outcome cannot certify a scientific result.
"""
    if science is None or science.fidelity == 'proxy':
        return {'status': 'UNKNOWN', 'source_ref': source_ref, 'reason': 'scientific_model_unavailable_or_proxy'}
    declared = science.inference.get('status')
    if declared is not None and declared != 'VALID':
        return {'status': declared if declared in ('INVALID', 'UNKNOWN', 'NOT_AVAILABLE') else 'UNKNOWN',
                'source_ref': source_ref, 'reason': 'estimator_outcome', 'declared_status': declared}
    if evaluation_status is not None:
        if not isinstance(evaluation_status, dict):
            raise PlannerError('SCIENCE_STATUS_INVALID', 'Оцениватель должен вернуть объект evaluation_status')
        if evaluation_status.get('feasibility_reason'):
            return {'status': 'UNKNOWN', 'source_ref': source_ref, 'reason': evaluation_status['feasibility_reason']}
    if science.metrics.get('identifiable') is False:
        return {'status': 'UNKNOWN', 'source_ref': source_ref, 'reason': 'scientific_parameters_unidentifiable'}
    return {'status': 'VALID', 'source_ref': source_ref}


class IntentEvaluationFamily:
    execution_kind = 'worker'

    def validate(self, protocol):
        definition = protocol.to_dict()
        if definition['resume_policy'] != 'restart_case':
            raise PlannerError('EXPERIMENT_RESUME_UNSUPPORTED', 'Intent evaluation повторяет незавершённую ячейку из исходного snapshot')
        for case in definition['inputs']['cases']:
            if set(case['snapshot']) != {'intent'}:
                raise PlannerError('EXPERIMENT_CASE_INVALID', 'Для intent_evaluation нужен snapshot с полным intent')
            intent = ExperimentIntent.from_dict(case['snapshot']['intent'])
            if intent.scenario.scenario != definition['scenario_id']:
                raise PlannerError('EXPERIMENT_CASE_INVALID', 'Сценарий intent отличается от протокола')
        for method in definition['methods']:
            config = method['configuration']
            if (set(config) - {'scheduler', 'repair_limit', 'gds'} or not {'scheduler', 'repair_limit'} <= set(config)
                    or not isinstance(config['scheduler'], str) or not config['scheduler']
                    or type(config['repair_limit']) is not int or not 0 <= config['repair_limit'] <= 100
                    or not isinstance(config.get('gds', {}), dict) or 'seed' in config.get('gds', {})):
                raise PlannerError('EXPERIMENT_METHOD_INVALID', 'Метод требует scheduler, repair_limit и необязательные gds options')
        if any(not metric.metric_id.startswith(('science:', 'twin:', 'objective:', 'compute:')) for metric in protocol.metrics):
            raise PlannerError('EXPERIMENT_METRIC_INVALID', 'Укажите источник метрики: science:, twin:, objective: или compute:')

    def run_case(self, planner, protocol, case, method, seed):
        intent = planner.materialize(ExperimentIntent.from_dict(case['snapshot']['intent']))
        original = intent.to_dict()
        physical = deepcopy(intent.scenario.to_dict())
        physical['profile'].pop('scheduler', None)
        physical['profile'].pop('outer', None)
        physical['config'].pop('gds', None)
        intent.seed = seed
        intent.scenario.seed = seed
        intent.scenario.profile.scheduler = method['configuration']['scheduler']
        if 'gds' in method['configuration']:
            intent.scenario.config['gds'] = deepcopy(method['configuration']['gds'])
        intent.scenario.config.setdefault('gds', {})['seed'] = seed
        intent.name = 'experiment-intent-' + digest({'input': case['input_hash'], 'method': method, 'seed': seed})[:20]
        if intent.name not in {item.name for item in planner.project.get_items()}:
            planner.project.add_item(intent)
        evaluation = planner.evaluate(intent, repair_limit=method['configuration']['repair_limit'])
        evaluation = planner.materialize(evaluation)
        manifest = json.loads((planner.run_directory / 'manifest.json').read_text())
        model_identity = digest({'physical_scenario': physical, 'versions': manifest['versions']})
        reference = 'evaluation:' + evaluation.name + ':' + evaluation.fingerprint()
        scopes, checks = [], {}
        try:
            require_checked(evaluation.schedule)
            checks['structural'] = {'status': 'VALID', 'source_ref': reference}
            scopes.append('structural')
        except PlannerError:
            proven_invalid = evaluation.schedule.status == 'INFEASIBLE' and not any(
                value.severity == 'unknown' for value in evaluation.schedule.violations)
            checks['structural'] = {'status': 'INVALID' if proven_invalid else 'UNKNOWN',
                                    'source_ref': reference}
        execution = evaluation.twin
        if execution is not None and execution.success:
            scopes.append('model_feasible')
            checks['dynamics'] = {'status': 'VALID', 'source_ref': reference}
            from mission_planner.plugins.twin.spacecraft.spacecraft_transition import native_evidence
            native = native_evidence(execution)
            if native['status'] == 'SUCCESS' and native['binary_hash'] and native['inputs_unchanged']:
                scopes.append('SOAP_dynamic')
                checks['SOAP_dynamic'] = {'status': 'VALID', 'source_ref': native['artifacts']['provenance']}
        else:
            checks['dynamics'] = {'status': 'UNKNOWN', 'source_ref': reference,
                                  'reason': 'execution_failed_or_unavailable; inspect_original_violations'}
        science = evaluation.science
        science_requested = (bool(intent.scenario.profile.observation or intent.scenario.profile.science)
            or science is not None or 'science' in protocol.to_dict()['fidelity_policy']['required_checks']
            or any(metric.metric_id.startswith('science:') or metric.scope == 'science_evaluated' or metric.kind == 'science'
                   for metric in protocol.metrics))
        if science_requested:
            checks['science'] = science_check(science, reference)
        if science is not None and science.fidelity not in ('proxy', 'workflow_placeholder'):
            scopes.append('science_evaluated')
        metrics = {}
        for metric in protocol.metrics:
            prefix, key = metric.metric_id.split(':', 1)
            source = science if prefix == 'science' else execution if prefix == 'twin' else evaluation
            if prefix == 'compute':
                continue
            values = evaluation.objectives if prefix == 'objective' else source.metrics if source is not None else {}
            units = evaluation.objective_units if prefix == 'objective' else source.metric_units if source is not None else {}
            metrics[metric.metric_id] = {'value': values.get(key), 'unit': units.get(key), 'source_ref': reference,
                'identifiable': science.metrics.get('identifiable') if science is not None else None}
        outcomes = [checks[key]['status'] for key in ('structural', 'dynamics')]
        if science_requested:
            outcomes.append(checks['science']['status'])
        status = ('INVALID' if 'INVALID' in outcomes else
                  'VALID' if evaluation.feasible and all(value == 'VALID' for value in outcomes) else 'UNKNOWN')
        return {'status': status, 'metrics': metrics,
            'verified_scopes': scopes, 'checks': checks, 'provenance': {
                'model_identity': model_identity, 'source_input_hash': case['input_hash'],
                'source_intent_fingerprint': digest(original), 'evaluated_intent': intent.name,
                'result_name': evaluation.name, 'result_fingerprint': evaluation.fingerprint(),
                'schedule_hash': schedule_hash(evaluation.schedule), 'method': deepcopy(method),
                'science_fidelity': science.fidelity if science is not None else None,
                'schedule_violations': [value.to_dict() for value in evaluation.schedule.violations],
                'execution_violations': [value.to_dict() for value in execution.feedback.violations] if execution is not None else None,
                'hardware_certified': False}}
