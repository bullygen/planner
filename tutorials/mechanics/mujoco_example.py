"""Новый внешний цифровой двойник: один шарнир MuJoCo и общий GDS.

Физику рассчитывает публичный Python API mujoco-core. Здесь описаны только
входы, перевод команд, сохранение отсчётов и связь с планировщиком.
Это учебный механический объект, не модификация AntennaTwin или SoapTwin.
"""
import argparse
import json
import math
from itertools import pairwise
from pathlib import Path

import gds

from mission_planner.app.extensions import ApplicationPlugin, ExampleTemplate, ScenarioWorkflow
from mission_planner.app.registry import engine_spec
from mission_planner.domain import (
    Action,
    DynamicConstraintFeedback,
    EngineProfile,
    ExperimentIntent,
    Goals,
    ObservationGoal,
    ScenarioSnapshot,
    ScheduleCandidate,
    TimeWindow,
    TwinRunResult,
    Violation,
)
from mission_planner.domain.dynamics import checked_twin_result
from mission_planner.domain.plans import require_checked, schedule_hash
from mission_planner.errors import PlannerError
from mission_planner.plugins.scheduler.optimization.gds_adapter import GdsScheduler
from mission_planner.ports.execution_measurements import measured_engine_method
from mission_planner.ports.runtime_budget import check_budget, consume_simulator_call
from mission_planner.storage.local_project_store import digest

SCENARIO = 'example-mujoco-mechanism'


def _finite(value, name, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or positive and value <= 0:
        raise PlannerError('MECHANISM_INPUT_INVALID', 'Нужна конечная величина в указанных единицах', field=name)
    return float(value)


class MujocoTwin:
    """Внешняя динамика одного маятника; все прогоны начинаются с явного состояния."""

    SCENARIOS = (SCENARIO,)
    IMPLEMENTATION_PACKAGES = ('mujoco-core', 'asc-mission-planner')

    def __init__(self):
        self.native_runs = 0
        self._control = None
        self.spec = engine_spec(type(self), 'twin', 'example-mujoco',
            planning_prefix=True, stateful=False, prefix_replay=True, single_hinge=True)

    def bind_run_control(self, control):
        """Получить общий контроль worker; физические входы при этом не меняются."""
        self._control = control

    def _check_control(self):
        if self._control is not None:
            self._control.check()
        else:
            check_budget()

    @measured_engine_method('l3_simulator_calls')
    def simulate_nominal(self, schedule, seed=42):
        """Рассчитать проверенный план; успешность относится к модели и заданным допускам."""
        require_checked(schedule)
        return self._run(schedule, seed, scope='execution')

    def forecast_prefix(self, schedule, seed=42):
        """Рассчитать команды префикса; результат не является сертификатом полного плана."""
        probe = schedule.clone()
        probe.status, probe.checked_hash = 'DRAFT', None
        return self._run(probe, seed, scope='planning_prefix')

    def _run(self, schedule, seed, *, scope):
        import mujoco
        parameters = schedule.scenario.config['mechanism']
        values = {key: _finite(parameters[key], key, positive=True) for key in
                  ('length_m', 'mass_kg', 'inertia_com_kg_m2', 'gravity_m_s2', 'step_s',
                   'max_abs_angle_rad', 'max_abs_velocity_rad_s')}
        angle = _finite(parameters['initial_angle_rad'], 'initial_angle_rad')
        velocity = _finite(parameters['initial_velocity_rad_s'], 'initial_velocity_rad_s')
        damping = _finite(parameters['damping_nm_s'], 'damping_nm_s')
        if damping < 0:
            raise PlannerError('MECHANISM_INPUT_INVALID', 'Демпфирование не может быть отрицательным')
        step = values['step_s']
        steps = round(schedule.scenario.horizon_s / step)
        budget = parameters['max_steps']
        if (type(budget) is not int or not 1 <= budget <= 100000 or steps > budget or steps < 1
                or abs(steps * step - schedule.scenario.horizon_s) > 1e-9):
            raise PlannerError('MECHANISM_STEP_BUDGET', 'Горизонт должен лежать на сетке и в бюджете интегрирования')
        commands = []
        for action in schedule.actions:
            if action.kind != 'apply_torque' or action.target_id != 'hinge' or action.resources != ['drive']:
                raise PlannerError('MECHANISM_COMMAND_INVALID', 'Поддержаны команды момента единственного привода')
            torque = _finite(action.parameters['torque_nm'], 'torque_nm')
            begin, end = round(action.start_s / step), round(action.get_end_s() / step)
            if (not 0 <= begin < end <= steps or abs(begin * step - action.start_s) > 1e-9
                    or abs(end * step - action.get_end_s()) > 1e-9):
                raise PlannerError('MECHANISM_TIME_GRID', 'Команда должна целиком лежать на сетке интегратора')
            commands.append((begin, end, torque, action))
        commands.sort(key=lambda item: item[0])
        if any(right[0] < left[1] for left, right in pairwise(commands)):
            raise PlannerError('MECHANISM_COMMAND_OVERLAP', 'Команды единственного привода не пересекаются')
        length, mass, inertia = (values[key] for key in ('length_m', 'mass_kg', 'inertia_com_kg_m2'))
        # Это описание тела и параметров для MuJoCo, не собственный интегратор.
        xml = f'''<mujoco model="single_joint">
<compiler angle="radian" inertiafromgeom="false"/>
<option timestep="{step}" integrator="RK4" gravity="0 0 {-values['gravity_m_s2']}"/>
<worldbody><body name="pendulum"><joint name="hinge" type="hinge" axis="0 1 0" damping="{damping}"/>
<inertial pos="0 0 {-length}" mass="{mass}" diaginertia="{inertia} {inertia} {inertia}"/>
<geom type="sphere" pos="0 0 {-length}" size="{length * 0.03}" contype="0" conaffinity="0"/>
</body></worldbody><actuator><motor name="drive" joint="hinge" gear="1"/></actuator></mujoco>'''
        self._check_control()
        consume_simulator_call()
        self.native_runs += 1
        model = mujoco.MjModel.from_xml_string(xml)
        data = mujoco.MjData(model)
        if (model.nq, model.nv, model.nu) != (1, 1, 1):
            raise PlannerError('MECHANISM_MODEL_INVALID', 'Пример требует один шарнир и один привод')
        data.qpos[0], data.qvel[0] = angle, velocity
        mujoco.mj_forward(model, data)
        rows, errors, failure_at = [], [], None
        for index in range(steps + 1):
            if index % 32 == 0:
                self._check_control()
            if index:
                mujoco.mj_step(model, data)
            command = next((item for item in commands if item[0] <= index < item[1]), None)
            torque = command[2] if command is not None else 0.0
            data.ctrl[0] = torque
            time_s, position, rate = float(data.time), float(data.qpos[0]), float(data.qvel[0])
            warnings = [i for i, warning in enumerate(data.warning) if warning.number]
            if not all(math.isfinite(value) for value in (time_s, position, rate)) or warnings:
                code, message = 'MUJOCO_UNCONFIRMED', 'Численный выход MuJoCo не подтверждён'
            elif abs(position) > values['max_abs_angle_rad'] or abs(rate) > values['max_abs_velocity_rad_s']:
                code, message = 'MECHANISM_LIMIT', 'Превышен заданный допуск угла или угловой скорости'
            else:
                code = None
            if not warnings and all(math.isfinite(value) for value in (time_s, position, rate)):
                rows.append({'table': 'joint', 'time_s': time_s, 'joint': 'hinge',
                             'angle_rad': position, 'velocity_rad_s': rate, 'command_torque_nm': torque})
            if code:
                failure_at = index * step
                errors.append(Violation(name='mechanism-limit', code=code, message=message,
                    activity_ids=[command[3].name] if command is not None else [],
                    time_range=[failure_at, failure_at], observed={'warning_indices': warnings}))
                break
        executed = [action.clone() for _, end, _, action in commands
                    if failure_at is None or end * step < failure_at - 1e-9]
        final = ({key: rows[-1][key] for key in ('time_s', 'angle_rad', 'velocity_rad_s')}
                 if rows else {'time_s': None, 'angle_rad': None, 'velocity_rad_s': None})
        return TwinRunResult(name=f'mujoco-{scope}-{schedule.name}', schedule=schedule.clone(), success=not errors,
            executed_actions=executed, final_state=final, telemetry=rows,
            telemetry_units={'time_s': 's', 'angle_rad': 'rad', 'velocity_rad_s': 'rad/s', 'command_torque_nm': 'N*m'},
            feedback=DynamicConstraintFeedback(name='mujoco-feedback', violations=errors),
            fidelity='native_prefix' if scope == 'planning_prefix' else 'native_dynamics',
            provenance={'scope': scope, 'library': 'mujoco', 'library_version': mujoco.__version__,
                        'integration_step_s': step, 'native_steps': index, 'seed': seed,
                        'engine': self.spec.to_dict()},
            applicability=['Учебное жёсткое тело с одним шарниром и идеальным приводом момента',
                           'Пределы проверяются на шагах интегратора; непрерывная оценка между ними не заявляется'])


class MechanismContext:
    """GDS хранит журнал команд; каждый физический прогноз вызывает тот же MuJoCo L3."""

    initial_state = (0.0,)
    resource_name = 'Привод шарнира'

    def __init__(self, scenario, goals, *, twin, origin_s, planning_quantum_s, prefix,
                 forecast_end_s, constraint_goals):
        if not callable(getattr(twin, 'forecast_prefix', None)):
            raise PlannerError('TWIN_PLANNING_UNSUPPORTED', 'Нужен forecast_prefix выбранного исполнителя')
        if any(goal.optional for goal in goals):
            raise PlannerError('MECHANISM_PLANNING_UNSUPPORTED', 'Учебный адаптер размещает обязательные команды')
        self.scenario, self.goals, self.twin = scenario, goals, twin
        self.origin_s, self.prefix = origin_s, prefix
        self.forecast_end_s = forecast_end_s
        self.counters = {'operation_provider_calls': 0, 'transition_provider_calls': 0,
                         'native_prefix_evaluations': 0, 'cache_hits': 0}
        self.cache = {}
        self.violation_codes = set()
        self.budget_exhausted = False
        self.identity = self._identity()
        self.budget = scenario.config['mechanism']['max_prefix_evaluations']
        if type(self.budget) is not int or not 1 <= self.budget <= 100:
            raise PlannerError('MECHANISM_PROBE_BUDGET', 'Задайте бюджет от 1 до 100 физических проб')

    def _identity(self):
        return digest({'scenario': self.scenario.to_dict(), 'goals': [goal.to_dict() for goal in self.goals],
                       'prefix': self.prefix.to_dict() if self.prefix is not None else None,
                       'twin': self.twin.spec.to_dict()})

    def assert_model_unchanged(self):
        if self._identity() != self.identity:
            raise PlannerError('PROVENANCE_INPUT_CHANGED', 'Входы физического поиска изменились')

    @staticmethod
    def records(state):
        values = list(state)
        if values == [0.0]:
            return []
        if not values or values[0] != 1 or (len(values) - 1) % 3:
            raise PlannerError('MECHANISM_STATE_INVALID', 'Неверный журнал команд GDS')
        return [tuple(values[index:index + 3]) for index in range(1, len(values), 3)]

    @staticmethod
    def state(records):
        return [1.0, *(float(value) for record in records for value in record)]

    def transition(self, request):
        self.counters['transition_provider_calls'] += 1
        # В этой модели изменение команды момента мгновенно; положение и
        # скорость продолжают рассчитываться MuJoCo, а не обнуляются.
        answer = gds.DurationResult()
        answer.status, answer.seconds = gds.DurationStatus.FEASIBLE, 0.0
        answer.end_state = self.state(self.records(request.state))
        answer.certificate = 'explicit-ideal-control-change'
        return answer

    def operation(self, request):
        self.counters['operation_provider_calls'] += 1
        goal = self.goals[request.after]
        answer = gds.DurationResult()
        answer.seconds = goal.duration_s
        if list(request.state) == [0.0]:
            answer.status, answer.certificate = gds.DurationStatus.FEASIBLE, 'nominal-duration-only'
            return answer
        self.assert_model_unchanged()
        records = [*self.records(request.state),
                   (request.after, self.origin_s + request.start_seconds, goal.duration_s)]
        key = tuple(records)
        if key in self.cache:
            result = self.cache[key]
            self.counters['cache_hits'] += 1
        else:
            if self.counters['native_prefix_evaluations'] >= self.budget:
                self.budget_exhausted = True
                answer.status, answer.diagnostic = gds.DurationStatus.TIMEOUT, 'Исчерпан бюджет физических проб'
                return answer
            scene = self.scenario.clone()
            complete = {int(record[0]) for record in records} == set(range(len(self.goals)))
            scene.horizon_s = self.forecast_end_s if complete else records[-1][1] + records[-1][2]
            actions = [action.clone() for action in self.prefix.actions] if self.prefix is not None else []
            for index, start, duration in records:
                selected = self.goals[int(index)]
                actions.append(Action(name=selected.name, goal_id=selected.name, target_id=selected.target_id,
                    kind=selected.kind, start_s=start, duration_s=duration, resources=selected.resources,
                    parameters=selected.parameters))
            goals = Goals(name='probe-goals', items={goal.name: goal.clone() for goal in self.goals})
            probe = ScheduleCandidate(name='mechanism-prefix', scenario=scene, goals=goals, actions=actions)
            identity = schedule_hash(probe)
            self.counters['native_prefix_evaluations'] += 1
            result = self.twin.forecast_prefix(probe, seed=scene.seed)
            checked_twin_result(result, probe, expected_hash=identity)
            result = {'success': result.success,
                      'violation_codes': [violation.code for violation in result.feedback.violations]}
            self.cache[key] = result
        self.violation_codes.update(result['violation_codes'])
        answer.certificate = digest({'inputs': self.identity, 'commands': records})
        answer.diagnostic = ', '.join(result['violation_codes'])
        if result['success']:
            answer.status, answer.end_state = gds.DurationStatus.FEASIBLE, self.state(records)
        elif 'MUJOCO_UNCONFIRMED' in result['violation_codes']:
            answer.status = gds.DurationStatus.UNKNOWN
        else:
            answer.status = gds.DurationStatus.INFEASIBLE
        return answer

    def install(self, problem, *, operation_wrapper=None):
        operation = operation_wrapper(self.operation) if operation_wrapper else self.operation
        problem.set_duration_provider(operation, 'mujoco-prefix-1.0')
        problem.set_transition_provider(self.transition, 'mujoco-prefix-1.0', True)

    def diagnostics(self):
        return {**self.counters, 'mode': 'full-prefix-replay', 'library': 'mujoco',
                'violation_codes': sorted(self.violation_codes), 'budget_exhausted': self.budget_exhausted}


class MechanismPlanningAdapter:
    """Преобразовать стандартный контекст L2 в прогнозы выбранного внешнего L3."""
    IMPLEMENTATION_PACKAGES = ('mujoco-core', 'asc-gds')

    def prepare(self, scenario, goals, **context):
        return MechanismContext(scenario, goals, **context)


def example_intent(*, seed=42):
    """Два импульса момента для учебного тела; единицы SI, никаких научных данных."""
    scene = ScenarioSnapshot(name='mechanism', scenario=SCENARIO,
        epoch_utc='2026-01-01T00:00:00Z', horizon_s=1.0, time_quantum_s=0.05, seed=seed,
        profile=EngineProfile(name='mujoco', scheduler='example-mujoco-gds', twin='example-mujoco'),
        config={'mechanism': {'length_m': 1.0, 'mass_kg': 1.0, 'inertia_com_kg_m2': 0.001,
            'gravity_m_s2': 9.81, 'step_s': 0.01, 'damping_nm_s': 0.0,
            'initial_angle_rad': 0.1, 'initial_velocity_rad_s': 0.0,
            'max_abs_angle_rad': 0.3, 'max_abs_velocity_rad_s': 2.0,
            'max_steps': 1000, 'max_prefix_evaluations': 30},
            'planning_metrics': {'action_kinds': ['apply_torque']},
            'objectives': [{'name': 'command_time', 'source': 'planning', 'metric': 'scheduled_time_s',
                            'direction': 'max', 'unit': 's'}]})
    goals = Goals(name='commands')
    for index, (begin, end, torque) in enumerate(((0.0, 0.4, 0.1), (0.5, 0.9, -0.1))):
        goals.add(ObservationGoal(name=f'pulse-{index}', target_id='hinge', kind='apply_torque',
            duration_s=0.2, windows=[TimeWindow(name=f'window-{index}', start_s=begin, end_s=end)],
            resources=['drive'], parameters={'torque_nm': torque}))
    return ExperimentIntent(name='mujoco-example', scenario=scene, goals=goals, seed=seed,
        provenance={'synthetic_hardware': True, 'purpose': 'external simulator API example'})


def register_engines(registry, *, artifact_store=None, project_id=None):
    twin = MujocoTwin()
    registry.register(twin)
    registry.register(GdsScheduler(twin=twin, dynamics_adapter=MechanismPlanningAdapter(),
        scenarios=(SCENARIO,), plugin_id='example-mujoco-gds'))


def prepare_workflow(name, source, operation, attributes, configuration):
    if name != source.scenario.scenario or configuration is not None:
        raise PlannerError('SCENARIO_INPUT', 'Маршрут требует свой тип задачи и параметры операций')
    return [(operation or 'evaluate', attributes)]


def application_plugin():
    return ApplicationPlugin(name='example-mujoco-mechanism', register_engines=register_engines,
        scenario_labels={SCENARIO: 'Механизм с одним шарниром'},
        examples={SCENARIO: ExampleTemplate(title='Два импульса момента в MuJoCo', factory=example_intent,
            instruction='Учебный механизм; физика во внешнем MuJoCo, наука выключена.')},
        scenario_workflows={SCENARIO: ScenarioWorkflow(input_type=ExperimentIntent, prepare=prepare_workflow)})


def run_example():
    from mission_planner.app.manipulator import MissionPlanner
    from mission_planner.domain import MissionProject
    from mission_planner.scenarios.builtin import application_plugin as builtins
    intent = example_intent()
    project = MissionProject(name='external-mechanism')
    project.add_item(intent)
    planner = MissionPlanner(project, plugins=(builtins(), application_plugin()))
    result = planner.evaluate(intent)
    return result, planner


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result, planner = run_example()
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'feasible': result.feasible, 'objectives': result.objectives,
        'prefixes': result.schedule.diagnostics.get('external_dynamics'),
        'native_runs': planner.registry.get('twin', 'example-mujoco').native_runs,
        'final_state': result.twin.final_state if result.twin is not None else None}, ensure_ascii=False))
    if not result.feasible:
        raise SystemExit(2)


if __name__ == '__main__':
    main()
