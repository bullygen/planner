"""Exercise documented installed L1-L5 providers through local MSB and a fresh worker.

Run each invocation through local_check. These short numerical and contract
checks do not establish scientific generalization, policy quality or hardware readiness.
"""

import argparse
import importlib
import json
import math
import sys
import tempfile
from pathlib import Path

from aps_app.jobs.job_manager import JobManager
from aps_app.jobs.worker import run_worker

import planner
from planner import MissionPlanner
from planner.domain import JobEnvelope
from planner.storage.local_project_store import ProjectStore
from planner.testing import assert_factory_isolated, assert_operation_contract, assert_request_rejected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('level', choices=['L1', 'L2', 'L3', 'L4', 'L5'])
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--budget-failure', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    assert sys.flags.isolated, 'Use the installed consumer with python -I'
    assert Path(planner.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    modules = {'L1': 'scipy_plan_optimizer', 'L2': 'scipy_scheduler_example',
               'L3': 'mujoco_planner_example', 'L4': 'scipy_spectrum_example', 'L5': 'external_ppo_example'}
    provider = importlib.import_module(modules[args.level])
    assert Path(provider.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    receipt = {'level': args.level, 'mode': 'worker' if args.worker else 'python',
               'core': planner.__file__, 'provider': provider.__file__, 'scientific_acceptance': False}
    with tempfile.TemporaryDirectory(prefix='aps-provider-') as temporary:
        store = ProjectStore(Path(temporary) / 'data')
        project = store.create('reference-' + args.level.lower())
        attributes = {}
        if args.level == 'L1':
            intent, variables = provider.example_intent()
            operation, kind, engine_id = 'optimize', 'outer', provider.optimizer_module.name
            attributes = {'variables': variables, 'parameters': {'maxiter': 0, 'popsize': 5}}
        elif args.level == 'L2':
            intent = provider.example_intent()
            operation, kind, engine_id = 'schedule', 'scheduler', provider.scheduler_module.name
        elif args.level == 'L3':
            intent = provider.example_intent()
            operation, kind, engine_id = 'simulate', 'twin', provider.mujoco_module.name
        elif args.level == 'L4':
            intent = provider.example_intent(science=True)
            operation, kind, engine_id = 'infer', 'science', provider.science_module.name
        else:
            intent = provider.example_intent()
            intent.scenario.config['module_parameters'] = {provider.training_module.name: {'steps': 4}}
            operation, kind, engine_id = 'train', 'training', provider.training_module.name
        project.add_item(intent)
        api = MissionPlanner(project, artifact_store=store, run_directory=Path(temporary) / 'direct')
        assert api.registry.get(kind, engine_id).spec.plugin_id == engine_id
        receipt['factory'] = assert_factory_isolated(api.registry.factories[kind, engine_id], project)
        subject = api.schedule(intent) if args.level in {'L3', 'L4'} else intent
        if args.level == 'L4':
            subject = api.synthesize(api.simulate(subject))

        def verify(result):
            if args.level == 'L1':
                assert result.results['engine'] == 'scipy.differential_evolution'
                assert result.results['front'] and not result.results['global_optimum_proven']
                assert all(20. <= point['objectives']['exposure'] <= 25. for point in result.results['front'])
                receipt['reference'] = 'declared exposure bounds; no global optimum claim'
            elif args.level == 'L2':
                assert result.status == 'FEASIBLE' and result.checked_hash
                assert [action.start_s for action in result.actions] == [60., 180.]
                assert result.diagnostics['assignment']['cost_unit'] == 's'
                assert result.diagnostics['assignment']['cost_s'] == 0.
                receipt['reference'] = 'declared slot assignment and independent antenna dynamics'
            elif args.level == 'L3':
                assert result.success and len(result.executed_actions) == 2
                assert abs(result.final_state['time_s'] - 1.) < 1e-10
                parameters = intent.scenario.config['mechanism']
                inertia = parameters['inertia_com_kg_m2'] + parameters['mass_kg'] * parameters['length_m'] ** 2
                stiffness = parameters['mass_kg'] * parameters['gravity_m_s2'] * parameters['length_m']
                omega = math.sqrt(stiffness / inertia)
                expected = parameters['initial_angle_rad'] * math.cos(omega)
                expected += parameters['initial_velocity_rad_s'] / omega * math.sin(omega)
                for action in result.executed_actions:
                    expected += action.parameters['torque_nm'] / stiffness * (
                        math.cos(omega * max(0., 1. - action.get_end_s()))
                        - math.cos(omega * max(0., 1. - action.start_s)))
                assert abs(result.final_state['angle_rad'] - expected) < 5e-4
                assert result.telemetry_units['angle_rad'] == 'rad'
                receipt['reference'] = {'small_angle_rad': expected, 'native_rad': result.final_state['angle_rad'],
                                        'tolerance_rad': 5e-4}
            elif args.level == 'L4':
                metrics = result.metrics
                assert result.inference['identifiable'] and metrics['index_sigma'] > 0.
                assert abs(metrics['spectral_index'] + .7) < 5 * metrics['index_sigma']
                assert result.metric_units['reference_flux_jy'] == 'Jy'
                assert result.metric_units['spectral_index'] == '1'
                assert result.fidelity == 'synthetic_radiometer'
                receipt['reference'] = {'spectral_index': metrics['spectral_index'],
                                        'index_sigma': metrics['index_sigma'], 'synthetic_truth': -.7}
            else:
                assert result.state == 'COMPLETE' and result.metrics['steps'] == 4 and result.artifacts
                receipt['reference'] = 'four PPO steps with L2/L3 rewards; no policy-quality claim'

        assert_request_rejected(api, operation, subject, attributes | {'unexpected_control': True},
                                code='OPERATION_PARAMETERS_INVALID')
        if args.worker:
            store.save(project.name, project)
            jobs = JobManager(store)
            submitted = attributes | ({'compute_budget': {'wall_time_s': .01}} if args.budget_failure else {})
            job = jobs.enqueue(project.name, operation, subject.name, submitted, 'reference-contract', project.fingerprint())
            envelope = JobEnvelope.from_dict(jobs.read_request(job))
            receipt['idempotency_key'] = envelope.idempotency_key
            receipt['executor'] = envelope.provenance['executor']
            api.close()
            run_worker(store.root, kind=job['execution_kind'], once=True, job_id=job['id'])
            final = jobs.get(job['id'])
            receipt['worker_status'] = final['status']
            if args.budget_failure:
                assert final['status'] == 'FAILED' and 'COMPUTE_BUDGET_EXHAUSTED' in final['error'], final
                assert final['result_name'] is None
            else:
                assert final['status'] == 'COMPLETE', final
                verify(store.open(project.name).get_item(final['result_name']))
                directory = store.project_path(project.name) / 'runs' / job['id']
                receipt['execution'] = json.loads((directory / 'execution-receipt.json').read_text())
                assert Path(receipt['execution']['environment']['package_root']).is_relative_to(Path(sys.prefix))
        else:
            result = assert_operation_contract(api, operation, subject, attributes=attributes, verify=verify)
            if args.level == 'L5':
                proposed = api.propose(intent, model_entry=result, sandbox=True)
                assert proposed.feasible and proposed.science is None
                assert api.train(intent, resume=True).to_dict() == result.to_dict()
                receipt['checkpoint_reused'] = True
            api.close()
    args.output.write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    main()
