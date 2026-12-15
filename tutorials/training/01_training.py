"""CPU пример: MSB dataset, training; с заданным benchmark, регистрация.

Запуск: python tutorials/training/01_training.py --data-root /data/tutorial-training
Зависимости устанавливаются заранее по docs/planner/deployment/DEPENDENCIES.md. Учебная сеть не
получает production status, размер набора не достаточен для научной приёмки.
"""
import argparse
import sys
import json
from planner import MissionPlanner
from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.workflow.pipelines import dataset_pipeline, training_pipeline
from planner.storage.local_project_store import ProjectStore
from planner.presets.antenna import network_scan_program


def build_antenna_input(*, seed=42, scan_count=8):
    """Учебная сеть из трёх синтетических станций с одинаковыми приводами."""
    station = {
        "initial_state": {"az_deg": 180., "el_deg": 45.},
        "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.],
        "min_elevation_deg": 10.,
        "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
        "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5.,
        "settle_s": 2.,
    }
    config = {
        "description": "Учебные станции с заданными координатами и пределами движения приводов",
        "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3,
        "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5.,
        "constraints": [],
        "target_observations_per_day": 1400,
        "observation_unit": "network_scan",
        "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
    }
    # Максимизируем время сканов и охват целей, минимизируем суммарное время станций.
    return network_scan_program(
        seed=seed, scan_count=scan_count, duration_s=25., config=config,
        epoch_utc="2026-10-09T00:00:00Z", horizon_s=float(scan_count * 120 + 60), time_quantum_s=5.,
        station=station, locations_deg=[(-20, 40), (0, 55), (30, 45)], altitude_m=100.,
        offsets_rad_dec_deg=[(-0.65, 10), (0.6, 15), (-0.25, 70), (0.4, -5)],
    )

def build_training_input(*, seed=42):
    """Каждый split имеет отдельное семейство; стандартный путь использует критерии расписания."""
    from planner.domain import ScenarioGeneratorConfig
    families = [{'family_id': split + '-antenna', 'split': split, 'instances': 1, 'seed': seed + index, 'intent': build_antenna_input(seed=seed + index, scan_count=2 + index).to_dict(), 'objective_names': ['scheduled_time']} for index, split in enumerate(('train', 'validation', 'test', 'ood_test'))]
    configuration = {'generation': {'max_instances': 4, 'families': families}, 'teacher': {'restarts': 3}, 'perturbations': {'per_plan': 2, 'seed': seed, 'move_slots': 2}, 'selection': {'max_rollouts': 12, 'per_instance': 1}, 'simulation': {'workers': 1, 'diagnostic_every': 0}, 'science': {'enabled': False, 'workers': 1}, 'dataset': {'max_pairs_per_instance': 16}}
    return ScenarioGeneratorConfig(name='training-demo', config=configuration, provenance={'purpose': 'software_pipeline_smoke', 'production_training': False})

def training_configuration(*, seed=42):
    """Небольшая исследовательская сеть; стандартная рабочая архитектура остаётся 53M."""
    return {'seed': seed, 'stages': [{'name': 'gds_imitation_pretrain', 'epochs': 2}, {'name': 'simulator_value_training', 'epochs': 2}], 'architecture': {'hidden_size': 128, 'layers': 4, 'attention_heads': 8, 'feedforward_size': 512, 'dropout': 0.1}, 'device': 'cpu', 'cpu_threads': 1, 'max_parameters': 2000000, 'max_training_steps': 64, 'max_validation_steps': 64, 'shuffle_buffer': 32, 'learning_rate': 0.001, 'weight_decay': 0.01, 'gradient_clip_norm': 1.0, 'deterministic': True, 'batch_size': 1, 'optimizer': {'name': 'adamw', 'betas': [0.9, 0.999], 'eps': 1e-08, 'amsgrad': False, 'foreach': False}, 'loss_weights': {'policy': 1.0, 'outcome': {}, 'ranking': {}}}

def run_experiment(planner, project, run, *, benchmark=None):
    """Один и тот же MSB-граф сохраняет метки учителя, исполнение L3 и обученные веса."""
    source = build_training_input()
    if source.name not in {item.name for item in project.get_items()}:
        source = planner.configure(project, entity=source.to_dict())
    else:
        source = project.get_item(source.name)
    pipeline = {**dataset_pipeline(source.config, source=source.name), 'training': {'operation': 'train', 'obj': '@dataset', 'configuration': training_configuration()}}
    if benchmark is not None:
        pipeline = training_pipeline(source.config, source=source.name, training=training_configuration(), benchmark=benchmark)
    from planner.storage.local_project_store import atomic_json
    atomic_json(run / 'pipeline.json', pipeline)
    result = planner.pipeline(json.loads((run / 'pipeline.json').read_text()), raise_on_error=False)
    return result

def main():
    """Повторный запуск сохраняет completed teacher/simulation/epoch checkpoints."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', required=True)
    parser.add_argument('--project', default='training-tutorial')
    parser.add_argument('--benchmark-config', help='JSON критериев сравнения: с ним выполняется полный train, benchmark, register')
    arguments = parser.parse_args()
    store = ProjectStore(arguments.data_root)
    project = store.open(arguments.project) if store.project_path(arguments.project).exists() else store.create(arguments.project)
    run = store.project_path(project.name) / 'runs' / 'tutorial-training'
    run.mkdir(parents=True, exist_ok=True)
    from pathlib import Path
    benchmark = json.loads(Path(arguments.benchmark_config).read_text()) if arguments.benchmark_config else None
    with MissionPlanner(project, artifact_store=store, run_directory=run, journal_path=run / 'journal.json') as planner:
        result = run_experiment(planner, project, run, benchmark=benchmark)
    store.save(project.name, project)
    if result.failed:
        print(json.dumps({'failed_steps': result.failed, 'project_path': str(store.project_path(project.name))}, ensure_ascii=False))
        print(PlannerError('SCENARIO_RUN_FAILED', 'Проверьте первый незавершённый шаг в failed_steps'), file=sys.stderr)
        raise SystemExit(2)
    entry = result.output
    print(json.dumps({'result': entry.name, 'type': type(entry).__name__, 'state': entry.state, 'project_path': str(store.project_path(project.name))}, ensure_ascii=False, indent=2))
if __name__ == '__main__':
    main()
