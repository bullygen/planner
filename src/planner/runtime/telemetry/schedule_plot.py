"""Draw simultaneous operations of one resource on separate Matplotlib rows."""
from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush

from planner.errors import PlannerError
from planner.runtime.telemetry.schedule_activities import ActivityProjection, drive_intervals, participant_intervals, visible_activities


@dataclass(frozen=True)
class Slot:
    start: float
    duration: float
    mode: str
    target: str
    action_id: str
    locked: bool
    drive: bool


DRIVE_MODES = {'mount_acquire', 'mount_track', 'track', 'slew', 'settle', 'hold', 'stabilize', 'dump', 'scan_motion', 'stop'}
RADIO = {'transmit': ('Передача (TX)', '#82633c'), 'receive': ('Приём (RX)', '#147967')}
MOTION = {'mount_track': ('сопров.', '#517956'), 'mount_acquire': ('навед.', '#a24d38'),
          'track': ('lock', '#287a69'), 'slew': ('slew', '#76569a')}
STYLES = {**MOTION, 'transmit': ('TX', RADIO['transmit'][1]), 'receive': ('RX', RADIO['receive'][1]),
          'expose': ('EXP', '#147eaa'), 'hold': ('lock', '#365f91')}


def _lanes(slots):
    """Interval partition on half-open times. Keep contact above drive when they coincide."""
    slots.sort(key=lambda slot: (slot.start, slot.action_id, slot.mode))
    latest = {True: -float('inf'), False: -float('inf')}
    for slot in slots:
        if slot.start < latest[not slot.drive]:
            bands = [[s for s in slots if not s.drive], [s for s in slots if s.drive]]
            break
        latest[slot.drive] = max(latest[slot.drive], slot.start + slot.duration)
    else:
        bands = [slots]
    for band in bands:
        lanes, active, free = [], [], []
        for slot in band:
            while active and active[0][0] <= slot.start:
                heappush(free, heappop(active)[1])
            if free:
                lane = heappop(free)
            else:
                lane = len(lanes)
                lanes.append([])
            lanes[lane].append(slot)
            heappush(active, (slot.start + slot.duration, lane))
        yield from lanes


def draw_schedule_rows(figure, axis, entity, *, actions=None, history=(), interrupted=(), planner=None):
    plan = getattr(entity, 'schedule', entity)
    actions = actions if actions is not None else getattr(plan, 'actions', ())
    if not actions:
        raise PlannerError('PLOT_EMPTY', 'Объект не содержит действий расписания')
    twin = entity if hasattr(entity, 'telemetry') else getattr(entity, 'twin', None)
    world, participants = None, ()
    if planner is not None:
        from planner.domain import DataProduct
        from planner.storage.local_project_store import digest
        stamp = plan.snapshot.provenance.get('system_program', {})
        if stamp.get('system_name'):
            obj = next((item for item in planner.project.get_items() if item.name == stamp['system_name']), None)
            if isinstance(obj, DataProduct) and digest(obj.data) == stamp.get('system_hash'):
                world = obj.data
        if twin is not None and twin.provenance.get('model_results'):
            from planner.runtime.system_science import recorded_system_execution
            participants = ((name, recorded_system_execution(planner, name, ref).telemetry)
                            for name, ref in twin.provenance['model_results'].items())
    projection = ActivityProjection(plan, world, getattr(twin, 'executed_actions', ()))
    by_id = {action.name: action for action in actions}
    visible = set(by_id)
    moves = drive_intervals(plan.state_trace, 0, plan.snapshot.horizon_s, projection, by_id, visible, 0, len(actions))
    if twin is not None and projection.domain in ('spacecraft', 'svlbi'):
        participants = [(None, twin.telemetry)]
    moves.extend(participant_intervals(plan, world, participants, 0, plan.snapshot.horizon_s, visible, 0,
                                       len(actions), projection=projection))
    by_actor = defaultdict(list)
    by_action = defaultdict(list)
    for move in moves:
        by_action[move['action_id']].append(move)
        by_actor[move['actor']].append(Slot(move['start_s'], move['duration_s'], move['mode'], move['target'],
                                            move['action_id'], False, True))
    for action in actions:
        parts = visible_activities(projection.project(action), action.start_s, action.duration_s, by_action.get(action.name, ()))
        for part in parts:
            by_actor[part['actor']].append(Slot(action.start_s, action.duration_s, part['mode'], action.target_id,
                                                action.name, action.locked, part['mode'] in DRIVE_MODES))
    labels = []
    for actor, slots in sorted(by_actor.items()):
        has_payload = any(not slot.drive for slot in slots)
        for lane in _lanes(slots):
            row = len(labels)
            modes = {slot.mode for slot in lane}
            title = projection.labels.get(actor, actor)
            radio = RADIO.get(next(iter(modes))) if len(modes) == 1 else None
            if radio:
                title += ', ' + radio[0]
            elif has_payload and all(slot.drive for slot in lane):
                title += ', Привод'
            labels.append(title)
            for slot in lane:
                label, color = STYLES.get(slot.mode, (slot.target, '#157a87'))
                if slot.action_id in interrupted:
                    color = '#a63735'
                elif slot.action_id in history:
                    color = '#6a7785'
                elif slot.locked:
                    color = '#d59b38'
                axis.barh(row, slot.duration, left=slot.start, height=.56, color=color, alpha=.85,
                          hatch='//' if slot.action_id in interrupted else None)
                if len(actions) < 30:
                    axis.annotate(label, (slot.start, row - .3), fontsize=7, in_layout=False)
    figure.set_figheight(max(figure.get_figheight(), min(32, 1.2 + .46 * len(labels))))
    axis.set(yticks=range(len(labels)), yticklabels=labels, xlabel='Время от эпохи, с',
             title='Расписание и занятость ресурсов')
    axis.invert_yaxis()

    # Keep every interval. Fit the captions to their rendered width on each lane.
    if axis.texts:
        figure.draw_without_rendering()
        ends = {}
        for label in sorted(axis.texts, key=lambda text: text.get_window_extent().x1):
            box = label.get_window_extent()
            lane = label.get_position()[1]
            if box.x0 < ends.get(lane, -float('inf')) or box.x1 > axis.bbox.x1:
                label.remove()
            else:
                ends[lane] = box.x1 + 4
