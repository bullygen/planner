"""Внешний PPO: выбор экспозиции антенной сети с настоящей проверкой L2/L3.

Архитектура и обучение принадлежат stable_baselines3. Маленькая одношаговая
Gym-среда показывает связь API, а не обученный научный планировщик.
Дополнительно установите stable-baselines3==2.7.1 и gymnasium==1.2.2
в среду планировщика. Запуск файла обучает четыре шага, применяет модель
и повторно читает её сохранение; --output задаёт новую папку результата.
"""
import random

import gymnasium as gym
import numpy as np

from planner.errors import PlannerError
from planner.integration import Module, plugin


import math
import erfa
from planner.domain import (
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    TimeWindow,
)
from planner.physics.astrometry.geometry import times

def build_antenna_input(*, seed=42, scan_count=8):
    """Явные физические входы этого опыта и окна сканов."""
    epoch = "2026-10-09T00:00:00Z"
    instant = times(epoch, 0., 0.)
    meridian = float(erfa.era00(instant.ut1.jd1, instant.ut1.jd2))
    stations = []
    for index, (longitude, latitude) in enumerate(((-20, 40), (0, 55), (30, 45))):
        stations.append({
            "station_id": f"synthetic-{index}", "name": f"Учебная станция {index + 1}",
            "available": True,
            "ecef_m": erfa.gd2gc(1, math.radians(longitude), math.radians(latitude), 100.).tolist(),
            "initial_state": {"az_deg": 180., "el_deg": 45.},
            "az_limits_deg": [-180., 540.], "el_limits_deg": [5., 90.], "min_elevation_deg": 10.,
            "max_az_speed_deg_s": 10., "max_el_speed_deg_s": 10.,
            "az_acceleration_deg_s2": 5., "el_acceleration_deg_s2": 5., "settle_s": 2.,
            "provenance": {"kind": "synthetic", "flight_validated": False},
        })
    sources = [{"source_id": f"source-{i}", "ra_rad": (meridian + offset) % (2 * math.pi),
                "dec_rad": math.radians(declination), "frame": "ICRF", "enabled": True,
                "provenance": {"kind": "synthetic"}}
               for i, (offset, declination) in enumerate(((-.65, 10), (.6, 15), (-.25, 70), (.4, -5)))]
    horizon = float(scan_count * 120 + 60)
    config = {
        "description": "Учебная геометрия и ограничения движения; не каталог физических станций",
        "sources": sources, "stations": stations, "eop": {"xp_rad": 0., "yp_rad": 0., "dut1_s": 0.},
        "minimum_stations_per_science_scan": 3, "scan_duration_range_s": [20., 30.],
        "geometry_step_s": 5., "constraints": [], "target_observations_per_day": 1400,
        "observation_unit": "network_scan", "data_latency": {"status": "not_modeled"},
        "gds": {"iterations": 300, "restarts": 2, "repair_steps": 80, "seed": seed},
        "planning_metrics": {"action_kinds": ["science_scan"]},
        "objectives": [
            {"name": "scheduled_time", "source": "planning", "metric": "scheduled_time_s", "direction": "max", "unit": "s"},
            {"name": "station_time", "source": "planning", "metric": "resource_time_s", "direction": "min", "unit": "s"},
            {"name": "targets", "source": "planning", "metric": "target_count", "direction": "max", "unit": "1"},
        ],
    }
    scenario = ScenarioSnapshot(frame="ICRF", name="antenna-demo", scenario="antennaarray", epoch_utc=epoch,
                                horizon_s=horizon, time_quantum_s=5., seed=seed, config=config,
                                profile=EngineProfile(twin="antenna", name="scheduling"), sandbox=True)
    goals = Goals(name="goals")
    for index in range(scan_count):
        goals.add(ObservationGoal(name=f"scan-{index}", target_id=sources[index % len(sources)]["source_id"],
                                  kind="science_scan", duration_s=25., resources=[s["station_id"] for s in stations],
                                  windows=[TimeWindow(name="window", start_s=60. + index * 120,
                                                      end_s=100. + index * 120)]))
    return ExperimentIntent(name="antenna-demo", scenario=scenario, goals=goals, seed=seed)


def observation(intent):
    """Два безразмерных признака: горизонт и требуемая длительность скана."""
    goals = intent.goals.get_items()
    if intent.scenario.scenario != 'antennaarray' or len(goals) != 1 or goals[0].kind != 'science_scan':
        raise PlannerError('PPO_EXAMPLE_SCOPE', 'Учебная среда принимает один антенный скан')
    return np.asarray([intent.scenario.horizon_s / 600., goals[0].duration_s / 30.], dtype=np.float32)


def candidate(intent, action, durations):
    """Перевести дискретное действие политики в длительность, SI-секунды."""
    result = intent.clone()
    result.goals.get_items()[0].duration_s = float(durations[int(action)])
    return result


class ExposureEnv(gym.Env):
    """Один шаг — полное предложение программы, проверенное общим планировщиком."""

    def __init__(self, intent, context):
        self.intent, self.context = intent, context
        self.durations = context.parameters['durations_s']
        self.observation_space = gym.spaces.Box(0., np.inf, shape=(2,), dtype=np.float32)
        self.action_space = gym.spaces.Discrete(len(self.durations))
        self.values = []

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self.context.check()
        return observation(self.intent), {}

    def step(self, action):
        proposed = candidate(self.intent, action, self.durations)
        evaluation = self.context.evaluate(proposed)
        if evaluation.feasible:
            # Именно исполненные научные действия, а не обещанная длительность.
            exposure = sum(item.duration_s for item in evaluation.twin.executed_actions
                           if item.kind == 'science_scan')
            reward = exposure / self.intent.scenario.horizon_s
        else:
            reward = -1.  # Явная учебная штрафная функция, не физическое измерение.
        self.values.append(float(reward))
        return observation(self.intent), float(reward), True, False, {'feasible': evaluation.feasible}


def make_model(intent, context):
    """Создать стороннюю MLP actor/critic; встроенный PlannerNetwork не используется."""
    import torch
    from stable_baselines3 import PPO
    env = ExposureEnv(intent, context)
    model = PPO('MlpPolicy', env, n_steps=4, batch_size=4, n_epochs=1,
        learning_rate=1e-3, policy_kwargs={'net_arch': {'pi': [8], 'vf': [8]}},
        seed=context.seed, device='cpu', verbose=0)
    if context.files:
        saved = torch.load(context.files['state.pt'], map_location='cpu', weights_only=True)
        model.set_parameters(saved['parameters'], exact_match=True, device='cpu')
        model.num_timesteps = context.steps
        torch.set_rng_state(saved['torch_rng'])
        random.setstate(saved['python_rng'])
        name, values, position, has_gauss, cached = saved['numpy_rng']
        np.random.set_state((name, np.asarray(values, dtype=np.uint32), position, has_gauss, cached))
    return model, env


def save_model(model, context):
    """Только веса, optimizer и состояние генераторов; загрузка weights_only=True."""
    import torch
    name, values, position, has_gauss, cached = np.random.get_state()
    path = context.directory / 'state.pt'
    torch.save({'parameters': model.get_parameters(), 'torch_rng': torch.get_rng_state(),
        'python_rng': random.getstate(), 'numpy_rng': [name, values.tolist(), position, has_gauss, cached]}, path)
    return {'state.pt': path}


def train(intent, context):
    """Обучить PPO на проверенных программах; сохранять состояние после каждой пачки."""
    model, env = make_model(intent, context)
    target = context.parameters['steps']
    metadata = {'architecture': 'SB3 PPO MlpPolicy', 'resume_boundary': 'completed_rollout',
        'observation': ['horizon_s/600', 'scan_duration_s/30'], 'action': 'index_in_durations_s',
        'reward': 'executed_exposure_s/horizon_s; infeasible=-1', 'rewards': []}
    metadata['rewards'] = list(context.metadata.get('rewards', []))
    try:
        while model.num_timesteps < target:
            context.check()
            # Каждый вызов заканчивает rollout и обновление сети, а не обрывает их посередине.
            model.learn(total_timesteps=4, reset_num_timesteps=False,
                        callback=lambda locals_, globals_: (context.check() is None))
            metadata['rewards'].extend(env.values)
            env.values.clear()
            context.checkpoint(save_model(model, context), metadata=metadata, steps=model.num_timesteps)
        return context.model(save_model(model, context), metadata=metadata, steps=model.num_timesteps)
    finally:
        env.close()


def predict(intent, context):
    """Загрузить сохранённую внешнюю политику и предложить новый вход для L2/L3."""
    model, env = make_model(intent, context)
    try:
        action, _ = model.predict(observation(intent), deterministic=True)
        return candidate(intent, action, context.parameters['durations_s'])
    finally:
        env.close()


training_module = Module('example-external-ppo', 'L5', train, ('antennaarray',), predict=predict,
    packages=('stable-baselines3', 'gymnasium', 'torch', 'numpy'), parameters={
        'type': 'object', 'properties': {
            'steps': {'type': 'integer', 'minimum': 4, 'maximum': 64, 'multipleOf': 4, 'default': 8,
                      'title': 'Проверенных программ', 'description': 'Пачки по четыре шага Gym.'},
            'durations_s': {'type': 'array', 'items': {'type': 'number', 'minimum': 20, 'maximum': 30},
                            'minItems': 2, 'maxItems': 8, 'default': [20., 25.],
                            'title': 'Варианты экспозиции', 'x-unit': 's'},
        }, 'additionalProperties': False})
application_plugin = plugin(training_module)


def example_intent():
    """Один учебный скан; научная генерация выключена, геометрия и движение реальны в модели."""
    intent = build_antenna_input(scan_count=1)
    intent.scenario.config['training_module'] = training_module.name
    return intent


def run_example(directory, *, steps=4):
    """Обучить внешнюю модель, применить её и проверить чтение сохранения."""
    from pathlib import Path
    from planner import MissionPlanner
    from planner.plugins.builtin import application_plugin as builtins
    from planner.plugins.training.core.storage import by_role, read_json
    from planner.storage.local_project_store import ProjectStore
    root = Path(directory)
    store = ProjectStore(root / 'data')
    project = store.create('ppo-example')
    intent = example_intent()
    intent.scenario.config['module_parameters'] = {training_module.name: {'steps': steps}}
    project.add_item(intent)
    # Select one copy of this provider even if the example package is already installed.
    planner = MissionPlanner(project, plugins=(builtins(), application_plugin()),
                             artifact_store=store, run_directory=root / 'run')
    model = planner.train(intent)
    assert model.state == 'COMPLETE' and model.metrics['steps'] == steps
    contract = read_json(planner, by_role(model, 'external-contract'))
    rewards = contract['metadata']['rewards']
    assert len(rewards) == steps
    assert set(rewards) <= {20. / intent.scenario.horizon_s, 25. / intent.scenario.horizon_s}
    result = planner.propose(intent, model_entry=model, sandbox=True)
    assert result.feasible and result.science is None
    assert planner.train(intent, resume=True).to_dict() == model.to_dict()
    store.save(project.name, project)
    return {'state': model.state, 'steps': steps, 'objectives': result.objectives,
            'objective_units': result.objective_units, 'science_enabled': False,
            'resumed_without_training': True}


def main():
    """Обучить, восстановить и проверить учебную политику через установленный planner."""
    import argparse
    import json
    from pathlib import Path
    from tempfile import TemporaryDirectory
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Новая папка для проекта и модели')
    parser.add_argument('--steps', type=int, default=4)
    args = parser.parse_args()
    if args.output is not None:
        print(json.dumps(run_example(args.output, steps=args.steps), ensure_ascii=False))
    else:
        with TemporaryDirectory(prefix='ppo-example-') as directory:
            print(json.dumps(run_example(directory, steps=args.steps), ensure_ascii=False))


if __name__ == '__main__':
    main()
