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


from planner.presets.antenna import build_antenna_input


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


def example_intent(*, steps=8):
    """Один учебный скан; научная генерация выключена, геометрия и движение реальны в модели."""
    intent = build_antenna_input(scan_count=1)
    training_module.use(intent, steps=steps)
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
    intent = example_intent(steps=steps)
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
