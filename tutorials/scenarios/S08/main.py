"""S08. Одна геометрия двухсекционного экрана и исполнение программы телескопа.

Положение правой отражающей секции задаётся в метрах. Механическая
квалификация, затенение и тепловой режим экрана неизвестны.
"""

import argparse
import json
from pathlib import Path

from planner.client.study import observation_results
from planner.presets.radiometer import configure_screen
from planner.program_source import experiment
from planner.world_source import load_world_project, run_world_program


def make_project(**options):
    if options:
        return make_variant(**options)
    return load_world_project(__file__, 'world.py')


def make_variant(**options):
    return configure_screen(make_project(), **options)


@experiment('sunshade-study')
def run_experiment(planner, project):
    """GDS выбирает начала, SOAP рассчитывает силы и моменты, радиометр оценивает сигнал."""
    world = project.get_item("screen-trial")
    program = planner.prepare(world)
    schedule = planner.schedule(program)
    check = planner.check(schedule)
    execute = planner.simulate(check, seed=42)
    measure = planner.synthesize(execute, seed=42)
    estimate = planner.infer(measure)
    return check, execute, measure, estimate


# Дополнительная серия в IDE проверяет разброс невязок при неизменной геометрии.
L1_SEARCH = {
    'variables': {'seed': 'measure/seed'},
    'metrics': {'chi_square': 'estimate/metrics/chi_square', 'dof': 'estimate/metrics/dof',
                'peak': 'execute/metrics/maximum_wheel_momentum_fraction'},
    'initial': [{'seed': 42}, {'seed': 43}],
    'generations': 2,
    'execution_kind': 'worker',
}


def next_population(rows):
    # Для двух независимых χ² с ν степенями свободы дисперсия разности равна 4ν.
    # При большом разбросе добавим ещё две реализации шума к контрольной.
    residuals = [row['metrics']['chi_square'] for row in rows]
    dof = rows[0]['metrics']['dof']
    count = 3 if (max(residuals) - min(residuals)) ** 2 > 4 * dof else 1
    seed = max(row['values']['seed'] for row in rows)
    return [{'seed': seed + i + 1} for i in range(count)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--right-y-m', type=float, help='Координата центра правой секции по Y, м')
    parser.add_argument('--short', action='store_true', help='Одна закреплённая экспозиция')
    parser.add_argument('--wheel-dumps', action='store_true', help='Расширенная программа с двумя разгрузками')
    parser.add_argument('--output', type=Path, help='Сохранить план, исполнение, измерения и оценку')
    args = parser.parse_args()
    project = make_project(right_y_m=args.right_y_m, compact=args.short, wheel_dumps=args.wheel_dumps)
    results = observation_results(project, run_experiment)
    print('Пиковая доля кинетического момента маховиков',
          results['execution']['metrics']['maximum_wheel_momentum_fraction'])
    if args.output:
        args.output.write_text(json.dumps(results, ensure_ascii=False), encoding='utf-8')


if __name__ == "__main__":
    run_world_program(main, make_project, run_experiment, generator='screen')
