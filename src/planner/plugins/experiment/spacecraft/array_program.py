"""Bind the receivers of one native space–ground VLBI experiment to world observations."""
from copy import deepcopy

from planner.domain import Goals, TimeWindow
from planner.errors import PlannerError


def array_objects(intent):
    """Ground coordinates describe a carrier; the named feed owns its receiving band."""
    config = intent.snapshot.config
    stations = {row['station_id']: row for row in config['stations']}
    objects = [{'id': 'station:' + sid, 'title': row.get('name') or sid, 'roles': ['carrier'],
                'stateful': 'ground_drive' in config, 'identity': {'ecef_m': deepcopy(row['ecef_m'])}} for sid, row in stations.items()]
    receivers = config['svlbi_receivers']
    if not isinstance(receivers, dict) or not receivers:
        raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Укажите приёмники интерферометра')
    for name, receiver in receivers.items():
        if not isinstance(name, str) or not name or not isinstance(receiver, dict):
            raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'У приёмника нужны имя, полоса и носитель')
        carrier, band = receiver.get('carrier'), receiver.get('band')
        station = next((sid for sid in stations if carrier == 'station:' + sid), None)
        bands = config['receiver_bands'] if carrier == 'spacecraft' else stations.get(station, {}).get('bands', [])
        if not isinstance(band, str) or band not in bands or set(receiver) != {'carrier', 'band'}:
            raise PlannerError('SYSTEM_INSTRUMENT_INVALID', 'Носитель и приёмная полоса должны быть объявлены', instrument=name)
        objects.append({'id': 'instrument:' + name, 'title': name, 'roles': ['instrument'], 'stateful': False,
                        **({'state_owner_id': carrier} if carrier == 'spacecraft' or 'ground_drive' in config else {}), 'identity': deepcopy(receiver)})
    return objects


def prepare_array_program(source, context):
    """Project editable world requests onto the native scan and its linked preparation."""
    from planner.runtime.system.timing import request_windows

    system = context.system
    if system['transfers'] or source.initial_schedule is not None or source.blocks:
        raise PlannerError('SYSTEM_PROGRAM_CONFIGURATION_UNSUPPORTED', 'Для общей передачи или готового плана требуется свой исполнитель')
    result = source.clone()
    goals = {goal.name: goal for goal in result.goals.get_items()}
    scans = {g.name for g in goals.values() if g.kind in {'science_scan', 'calibration_scan'}}
    if {row['id'] for row in system['observations']} != scans:
        raise PlannerError('SYSTEM_PROGRAM_COVERAGE', 'Для каждого скана требуется его объявленная программа наведения и калибровки')
    receivers = source.snapshot.config['svlbi_receivers']
    mounts = {row['instrument_id']: row for row in system['mounts']}
    # A change of target needs a declared native pointing for that direction.
    pointings = {}
    for goal in source.goals.get_items():
        if goal.name in scans and 'target_quaternion_wxyz' in goal.parameters:
            pointings.setdefault(goal.target_id, set()).add(tuple(goal.parameters['target_quaternion_wxyz']))
    declared = []
    for request in system['observations']:
        scan = goals[request['id']]
        src = context.object_id(request['target_id'])
        if not src.startswith('source:') or src[7:] not in pointings:
            raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED', 'Для направления скана требуется физическое наведение')
        participants = {}
        for component in request['instrument_ids']:
            binding = context.object_id(component)
            receiver = receivers.get(binding.removeprefix('instrument:')) if binding.startswith('instrument:') else None
            mount = mounts.get(component)
            if receiver is None or mount is None or context.object_id(mount['carrier_id']) != receiver['carrier']:
                raise PlannerError('SYSTEM_INSTRUMENT_MOUNT_MISMATCH', 'Приёмник должен быть установлен на свой носитель', component=component)
            if mount['position_m'] != [0.,0.,0.] or mount['quaternion_wxyz'] not in ([1.,0.,0.,0.], [-1.,0.,0.,0.]):
                raise PlannerError('SYSTEM_INSTRUMENT_MOUNT_MISMATCH', 'Модель задержек использует опорную точку и оси носителя')
            participants.setdefault(receiver['carrier'], []).append(receiver['band'])
        bands = set(scan.parameters['bands'])
        if 'spacecraft' not in participants or len(participants)<2 or any(set(bb) != bands for bb in participants.values()):
            raise PlannerError('SYSTEM_PROGRAM_INSTRUMENT_COMBINATION', 'Скану нужны совпадающие полосы бортового и наземных приёмников')
        stations = [key.removeprefix('station:') for key in participants if key != 'spacecraft']
        scan.parameters['ground_station_ids'] = stations
        scan.resources = list(dict.fromkeys([*scan.resources, *[key for key in participants if key != 'spacecraft']]))
        scan.windows = request_windows(request, selected=True, name='requested-observation')
        scan.duration_s = request['duration_s']
        if scan.target_id != src[7:]:
            options = pointings[src[7:]]
            if len(options) != 1:
                raise PlannerError('SYSTEM_PROGRAM_BINDING_REQUIRED', 'Новому направлению требуется однозначное наведение', goal=scan.name)
            scan.target_id = src[7:]
            scan.parameters['target_quaternion_wxyz'] = list(next(iter(options)))
        service_id = scan.parameters.get('service_goal_id')
        if service_id:
            service = goals[service_id]
            declared.append(service.name)
            if scan.windows and scan.windows[0].start_s < service.duration_s:
                raise PlannerError('SYSTEM_TIME_PROJECTION', 'Окно скана должно учитывать время подготовки', goal=scan.name)
            service.target_id = scan.target_id
            service.parameters['target_quaternion_wxyz'] = deepcopy(scan.parameters['target_quaternion_wxyz'])
            service.windows = [TimeWindow(name='before-observation', start_s=window.start_s-service.duration_s,
                                         end_s=window.end_s-scan.duration_s) for window in scan.windows]
        declared.append(scan.name)
    # Keep user-authored turns bound to their preparation if a world edit changes the subsequent target or window.
    for turn in goals.values():
        service = goals.get(turn.parameters.get('transition_to')) if turn.kind == 'slew' else None
        if service is not None:
            pointing = deepcopy(service.parameters['target_quaternion_wxyz'])
            turn.target_id = service.target_id
            turn.parameters['target_quaternion_wxyz'] = pointing
            turn.parameters['soap'] = {**turn.parameters['soap'], 'quaternion_wxyz': deepcopy(pointing)}
            if not service.windows:
                turn.windows = []
                continue
            begin, end = service.windows[0].start_s-turn.duration_s, service.windows[0].end_s-service.duration_s
            if begin < 0:
                raise PlannerError('SYSTEM_TIME_PROJECTION', 'Для заявленного поворота нет времени до подготовки', goal=turn.name)
            turn.windows = [TimeWindow(name='before-service',start_s=begin,end_s=end)]
    # Preserve the observation list when native JSON object keys have been sorted.
    result.goals = Goals(name=result.goals.name, isactive=result.goals.isactive,
        items={key: goals[key] for key in dict.fromkeys([*declared, *goals])})
    return context.result(result, support_goals=[name for name in goals if name not in scans])
