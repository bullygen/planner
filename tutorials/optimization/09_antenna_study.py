"""R08. Время успокоения антенн и шум одиночного приёмника на учебной сети."""
import argparse
import json
import os
from pathlib import Path

from planner.errors import PlannerError
from planner import MissionPlanner
from planner.domain import MissionProject
from planner.integration import EvaluationCache, Module, notebook_plugins
from planner.physics.instrumentation.radiometry import radiometer_sigma
from planner.presets.antenna import build_antenna_input

# Каталог ICRF. Время предпочтения отсчитывается от начала сеанса.
CATALOG = [
    dict(source_id='A', ra_rad=5.93486, dec_rad=0.17453, preferred_s=45),
    dict(source_id='B', ra_rad=0.90168, dec_rad=0.26180, preferred_s=135),
]
CASES = [dict(settle_s=t) for t in (0.5, 1, 2, 5)]
NOISE_LIMIT_JY = 0.3
ALGORITHM = 'series'  # Без L1. Для поиска укажите descending, all или bandwidth.
METRIC = 'settle'     # Для all можно максимизировать запас времени, указав margin.
PREVIOUS = None       # Имя выбранного отчёта в IDE для повторного анализа.
CASE_FILE = None      # Имя входного файла проекта со списком проб вместо CASES.


def generate(execution, context):
    """L4. Учитываем время накопления только выполненных сканов."""
    receiver = context.scenario.config['receiver']
    exposures = set(context.exposure_actions())
    return context.dataset(records=[
        dict(goal=scan.goal_id, station=station,
             noise_jy=radiometer_sigma(integration_s=scan.duration_s, **receiver))
        for scan in execution.executed_actions if scan.name in exposures
        for station in scan.resources])


def infer(dataset, context):
    noise = max((row['noise_jy'] for row in dataset.records), default=None)
    return context.science(metrics={'noise': noise}, units={'noise': 'Jy'},
                           inference={'measurements': dataset.records})


NETWORK = ('antennaarray',)
SCHEMA = {'type': 'object', 'required': ['records']}
OBSERVE = Module('scan-noise', 'L4.generate', generate, NETWORK,
                 observation_kinds=('science_scan',), data_schema=SCHEMA)
ANALYSE = Module('worst-noise', 'L4.infer', infer, NETWORK, data_schema=SCHEMA)


def experiment(settle_s, duration_s=25, sefd_jy=1000, catalog=CATALOG, bandwidth_hz=1e6):
    """Построить независимый вариант. GDS сам выбирает начало каждого скана."""
    intent = build_antenna_input(scan_count=len(catalog))
    config = intent.scenario.config
    config['gds'].update(iterations=40, restarts=1)
    config['sources'] = []
    config['objectives'] = []
    for goal, row in zip(intent.goals.get_items(), catalog, strict=True):
        source = dict(row)
        preferred = float(source.pop('preferred_s'))
        config['sources'].append(dict(source, frame='ICRF', enabled=True))
        goal.target_id = row['source_id']
        goal.duration_s = duration_s
        config['constraints'].append(dict(
            name='time-' + goal.name, kind='soft', approval_state='released',
            units={'suitability': '1'}, expression=dict(kind='suitability',
                goal_ids=[goal.name], source=f'1 / (1 + abs(start - {preferred}))')))
    for station in config['stations']:
        station['settle_s'] = settle_s
    config['receiver'] = dict(sefd_jy=sefd_jy, bandwidth_hz=bandwidth_hz, polarizations=1, efficiency=1.)
    OBSERVE.use(intent)
    ANALYSE.use(intent)
    return intent


def describe(result, requested):
    plan = result.schedule
    actions = result.twin.executed_actions if result.twin else []
    scans = [dict(goal=a.goal_id, start_s=a.start_s, duration_s=a.duration_s)
             for a in actions if a.kind == 'science_scan']
    missing = {g.name for g in plan.goals.get_items()} - {a['goal'] for a in scans}
    row = dict(requested=requested, scans=scans, missing=sorted(missing), status=plan.status,
               settle_s=plan.scenario.config['stations'][0]['settle_s'])
    if result.science and result.science.metrics.get('noise') is not None and scans and not missing:
        row.update(noise_jy=result.science.metrics['noise'],
                   measurements=result.science.inference['measurements'],
                   margin_s=min(t['time_s'] - t['slew_start_s'] - t['slew_duration_s']
                                for t in result.twin.telemetry))
        # Граница относится только к этим началам сканов и одинаковым приводным задержкам.
        row['boundary_s'] = row['margin_s'] + row['settle_s']
    return row


def decision(row, limit):
    if 'noise_jy' not in row:
        return 'Нет подтверждённого исполнения'
    if row['noise_jy'] > limit:
        return 'Шум выше предела'
    return None


def transition(rows):
    """Первая смена допуска в порядке проб. Пропущенные измерения не доказывают переход."""
    for i, (left, right) in enumerate(zip(rows, rows[1:])):
        if 'noise_jy' in left and 'noise_jy' in right and left['accepted'] != right['accepted']:
            return i, i + 1


def report(rows, limit, metric='settle', *, search=None):
    """Ранжировать серию самостоятельно или показать выбор алгоритма L1."""
    if search is not None:
        best = search['best']
    else:
        for row in rows:
            row['reason'] = decision(row, limit)
            row['accepted'] = row['reason'] is None
        best = max((i for i, r in enumerate(rows) if r['accepted']),
                   key=lambda i: rows[i][metric + '_s'], default=None)
    return dict(best=best, metric=metric, limit_jy=limit, transition=transition(rows), trials=rows)


def verify_boundary(planner, result, limit):
    """Проверить фиксированное расписание на границе и на 1 мс выше неё."""
    def check(settle):
        plan = result.schedule.clone()
        for station in plan.scenario.config['stations']:
            station['settle_s'] = settle
        return planner.check(plan)

    at = check(limit)
    above = check(limit + .001)
    return (at.status == 'FEASIBLE' and planner.simulate(at).success
            and any(v.code.endswith('SLEW_TOO_LONG') for v in above.violations))


def optimize(intent, context):
    """L1. Алгоритм получает допустимость и критерий после каждой пробы."""
    cases = context.inputs['variables']
    config = intent.scenario.config
    metric = config['objectives'][0]['name']
    limit = config['limit_jy']
    descending = config['algorithm'] == 'descending'
    if descending:
        if metric != 'settle':
            raise PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Остановка на первом успехе применима только к времени успокоения', field='metric')
        cases = sorted(cases, key=lambda x: x['settle_s'], reverse=True)

    def score(physical):
        row = describe(physical, {})
        if decision(row, limit) is None:
            return {metric: (row[metric + '_s'], 's')}

    rows = []
    best = index = None
    pending = list(cases)
    for i, case in enumerate(pending):
        point = context.evaluate(experiment(**case), score=score)
        row = describe(point, case)
        reason = None if point.feasible else decision(row, limit) or 'Критерий не выполнен'
        rows.append(dict(row, accepted=point.feasible, reason=reason))
        # Шум пропорционален 1/√B. Проверяем новую полосу один раз для каждой исходной пробы.
        if (config['algorithm'] == 'bandwidth' and i < len(cases)
                and 'noise_jy' in row and 0 < limit < row['noise_jy']):
            width = point.schedule.scenario.config['receiver']['bandwidth_hz']
            pending.append(dict(case, bandwidth_hz=width * (row['noise_jy'] / limit)**2))
        if point.feasible and (best is None or point.objectives[metric] > best.objectives[metric]):
            best, index = point, i
            if descending:
                break
    return context.front([best] if best is not None else [], trials=rows, best=index)


SEARCH = Module('r08-search', 'L1', optimize, NETWORK)


def open_study(directory):
    return MissionPlanner(MissionProject(name='R08'), plugins=notebook_plugins(OBSERVE, ANALYSE, SEARCH),
                          run_directory=directory)


def run(directory, cases=CASES, limit=NOISE_LIMIT_JY, algorithm='series', metric='settle'):
    with open_study(directory) as planner:
        if algorithm == 'series':
            cache = EvaluationCache.for_planner(planner)
            rows = []
            for case in cases:
                result, _ = cache.evaluate(experiment(**case), planner.evaluate)
                rows.append(describe(result, case))
            return report(rows, limit, metric)

        intent = experiment(**cases[0])
        SEARCH.use(intent)
        objective = dict(name=metric, source='script', metric=metric, direction='max', unit='s')
        intent.scenario.config.update(objectives=[objective], algorithm=algorithm, limit_jy=limit)
        result = planner.optimize(intent, variables=cases).results
        summary = report(result['trials'], limit, metric, search=result)
        winner = result['front'][0] if result['front'] else None
        if winner:
            plan = planner.project.get_item(winner['schedule'])
            summary['selected'] = [dict(source=a.target_id, stations=a.resources, start_s=a.start_s,
                                        duration_s=a.duration_s) for a in plan.actions if a.kind == 'science_scan']
        return dict(summary, units=result['objective_units'], objectives=winner and winner['objectives'])


def plot(result, path, case=None):
    """Показать J(θ) и измерения любого опыта без вызова моделей."""
    from matplotlib.figure import Figure
    fig = Figure(figsize=(9, 4), layout='constrained')
    score, detail = fig.subplots(1, 2)
    for row in result['trials']:
        if 'margin_s' in row:
            score.scatter(row['settle_s'], row['margin_s'], color='teal' if row['accepted'] else 'tomato')
    score.set(xlabel='Успокоение, с', ylabel='Минимальный запас, с', title='Запас времени на поворот')
    case = result['best'] if case is None else case
    if case is None:
        detail.set_title('Нет допустимого варианта')
    else:
        row = result['trials'][case]
        for scan in row['scans']:
            detail.barh(scan['goal'], scan['duration_s'], left=scan['start_s'], color='teal')
        detail.set(xlabel='Время от начала сеанса, с', title=f"Опыт {case + 1}. Успокоение {row['settle_s']} с")
    fig.savefig(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('r08'))
    parser.add_argument('--algorithm', choices=['series', 'descending', 'all', 'bandwidth'], default=ALGORITHM)
    parser.add_argument('--metric', choices=['settle', 'margin'])
    parser.add_argument('--limit', type=float)
    parser.add_argument('--case', type=int, help='Номер опыта с единицы')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--plot-only', type=Path, help='Готовый отчёт JSON')
    source.add_argument('--from-result', default=PREVIOUS, help='Имя входа в IDE')
    source.add_argument('--cases', default=CASE_FILE, help='Файл проекта со списком вариантов JSON')
    args = parser.parse_args()
    if sum(bool(value) for value in (args.cases, args.plot_only, args.from_result)) > 1:
        parser.error(str(PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Выберите один источник данных для запуска')))
    args.output.mkdir(parents=True, exist_ok=True)
    if args.plot_only or args.from_result:
        from planner.client.script import read_result
        data = json.loads(args.plot_only.read_bytes()) if args.plot_only else read_result(args.from_result)
        defaults = data if args.plot_only else {}
        limit = args.limit if args.limit is not None else defaults.get('limit_jy', NOISE_LIMIT_JY)
        metric = args.metric or defaults.get('metric', METRIC)
        if limit == data.get('limit_jy') and metric == data.get('metric') and 'best' in data:
            result = data
        else:
            result = report(data['trials'], limit, metric)
    else:
        cases = CASES
        if args.cases:
            from planner.client.script import input_path
            cases = json.loads(input_path(args.cases).read_bytes())
            if not isinstance(cases, list) or not cases or not all(isinstance(c, dict) and 'settle_s' in c for c in cases):
                parser.error(str(PlannerError('EXAMPLE_ARGUMENTS_INVALID', 'Нужен непустой список вариантов с полем settle_s', field='cases')))
        limit = NOISE_LIMIT_JY if args.limit is None else args.limit
        result = run(args.output, cases, limit=limit, algorithm=args.algorithm, metric=args.metric or METRIC)
    case = args.case
    if case is not None and not 1 <= case <= len(result['trials']):
        parser.error(str(PlannerError('EXAMPLE_ARGUMENTS_INVALID', f"Выберите номер опыта от 1 до {len(result['trials'])}", field='index')))

    if 'APS_SCRIPT_CONTEXT' in os.environ:
        outputs = json.loads(Path(os.environ['APS_SCRIPT_CONTEXT']).read_bytes())['outputs']
        target = Path(outputs.get('report') or next(iter(outputs.values())))
        chart = outputs.get('chart')
    else:
        target = args.output / 'report.json'
        chart = args.output / 'study.png'
    if chart:
        plot(result, chart, None if case is None else case - 1)
    if args.plot_only and target.resolve() == args.plot_only.resolve():
        target = args.output / 'comparison.json'
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    best = result['best']
    print('Лучший подтверждённый опыт', best + 1 if best is not None else 'не найден')


if __name__ == '__main__':
    main()
