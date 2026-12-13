"""Sampled pointing of a spacecraft transmitter relative to its mounting frame."""
import math

from planner.domain import Violation
from planner.errors import PlannerError
from planner.physics.antenna.antenna_motion import axis_motion, require_axis_limits
from planner.physics.spacecraft.orientation import virk_geometry_batch
from planner.ports.runtime_budget import check_budget


def validate_drive(mount):
    spec = mount['axis_drive']
    try:
        def pair(key):
            values = spec[key]
            if len(values) != 2 or not all(type(x) in (int, float) and math.isfinite(x) for x in values):
                raise ValueError(key)
            return values

        initial = pair('initial_deg')
        if not all(mount[key][0] <= angle <= mount[key][1] for key, angle in zip(('az_limits_deg', 'el_limits_deg'), initial)):
            raise ValueError('initial_deg')
        if min(*pair('max_speed_deg_s'), *pair('acceleration_deg_s2')) <= 0:
            raise ValueError('axis limits')
        if type(spec['prepoint_s']) not in (int,float) or not math.isfinite(spec['prepoint_s']) or spec['prepoint_s'] < 0:
            raise ValueError('prepoint_s')
        if not isinstance(spec['source'], str) or not spec['source'].strip():
            raise ValueError('source')
    except (ValueError, TypeError, KeyError) as error:
        raise PlannerError('MOUNT_DRIVE_INVALID', 'Нужны исходные углы, пределы скорости и ускорения двух осей, время наведения и источник') from error


def advance(state, command, mount, elapsed):
    """The command issued at the preceding sample is held until the next SOAP sample."""
    spec = mount['axis_drive']
    result = []
    for i, key in enumerate(('az_limits_deg', 'el_limits_deg')):
        pos, vel = state[i]
        motion = axis_motion(pos, vel, command[i], 0., spec['max_speed_deg_s'][i], spec['acceleration_deg_s2'][i])
        require_axis_limits(motion, mount[key])
        reached = motion.state(min(elapsed, motion.duration_s))
        result.append((reached['position_deg'], reached['velocity_deg_s']))
    return result


def tracker_trace(schedule, rows, eop):
    """A declared channel carries its axis state between contacts. Transmission requires sampled beam coverage."""
    by_channel, errors = {}, []
    for action in sorted(schedule.actions, key=lambda a: a.start_s):
        if action.kind.startswith('downlink'):
            for index, link in enumerate(action.parameters.get('ground_links', [])):
                if 'axis_drive' not in link.get('mount', {}):
                    errors.append(Violation(name='drive-'+str(len(errors)), code='0742_MOUNT_DYNAMICS_UNKNOWN',
                        message='Нет параметров привода передатчика', severity='unknown', activity_ids=[action.name],
                        time_range=[action.start_s, action.get_end_s()], observed={'link_index': index}))
                    continue
                if not isinstance(link.get('channel_id'), str) or not link['channel_id']:
                    raise PlannerError('MOUNT_DRIVE_INVALID', 'Для состояния привода требуется идентификатор канала передатчика')
                by_channel.setdefault(link['channel_id'], []).append((action, link))
    for channel, contacts in by_channel.items():
        mount = contacts[0][1]['mount']
        validate_drive(mount)
        state = [(v, 0.) for v in mount['axis_drive']['initial_deg']]
        command = list(mount['axis_drive']['initial_deg'])
        previous = 0.
        end = 0.
        for action, link in contacts:
            def fail(code, message, time, observed=None, *, severity='hard'):
                errors.append(Violation(name='drive-'+str(len(errors)), code=code, message=message,
                    activity_ids=[action.name], time_range=[time,time], observed=observed, severity=severity))

            if link['mount'] != mount or action.start_s < end:
                fail('0738_MOUNT_CHANNEL_CONFLICT', 'Один привод получил несовместимые команды или крепления', action.start_s)
                continue
            begin = max(end, action.start_s - mount['axis_drive']['prepoint_s'])
            # A causal body-state rollout can end while the independent radio
            # contact is still active. Check coverage up to that rollout boundary.
            end = min(action.get_end_s(), schedule.scenario.horizon_s)
            samples = [row for row in rows if begin <= row['time_s'] <= end]
            coverage = []
            for first in range(0, len(samples), 4096):
                check_budget()
                batch = samples[first:first+4096]
                views = virk_geometry_batch([[r['quat_'+k] for k in 'wxyz'] for r in batch],
                    [[r['coord_'+k]*1000 for k in 'xyz'] for r in batch], link['station_ecef_m'],
                    schedule.scenario.epoch_utc, [r['time_s'] for r in batch], eop, mount)
                for row, view in zip(batch, views):
                    now = row['time_s']
                    dt = now - previous
                    in_contact = action.start_s <= now <= end
                    if in_contact:
                        coverage.append(now)
                    if dt < 0:
                        fail('0743_MOUNT_TIME_INVALID', 'Нарушен порядок времени SOAP', now)
                        continue
                    old = state
                    state = advance(old, command, mount, dt)
                    previous = now
                    angles = [axis[0] for axis in state]
                    az, el = map(math.radians, angles)
                    ray = (math.cos(el)*math.cos(az), math.cos(el)*math.sin(az), math.sin(el))
                    error = math.degrees(math.acos(max(-1., min(1., sum(a*b for a,b in zip(ray, view['direction_mount']))))))
                    margin = mount['beam_deg']/2 - (error + mount['attitude_knowledge_deg'])
                    entry = {'time_s':now, 'channel_id':channel, 'station_id':link['station_id'], 'action_id':action.name,
                        'mode':'transmit' if in_contact else ('acquire' if margin < 0 else 'track'), 'az_deg':angles[0], 'el_deg':angles[1],
                        'pointing_error_deg':error, 'beam_margin_deg':margin, 'model':'rigid_two_axis_sampled'}
                    if dt > 0:
                        entry.update(az_mean_rate_deg_s=(angles[0]-old[0][0])/dt, el_mean_rate_deg_s=(angles[1]-old[1][0])/dt)
                    row.setdefault('transmitter_axes', []).append(entry)
                    if in_contact:
                        for geometry in row.get('downlink_geometry', []):
                            if geometry['action_id'] == action.name and action.parameters['ground_links'][geometry['link_index']]['channel_id'] == channel:
                                geometry['axis_model'] = entry['model']
                                geometry['pointing_error_deg'] = error
                    if in_contact and margin < 0:
                        fail('0737_MOUNT_BEAM_MISSED', 'На отсчёте передачи приёмная станция вне полуширины луча',
                             now, {'pointing_error_deg':error, 'beam_deg':mount['beam_deg'], 'beam_margin_deg':margin})
                    legal = view['mount_solutions_deg']
                    if legal:
                        command = min(legal, key=lambda pair: sum((a-b)**2 for a,b in zip(angles,pair)))
            if not coverage or coverage[0] != action.start_s or coverage[-1] != end:
                fail('0739_MOUNT_COVERAGE_MISSING', 'Для подтверждения передачи нужны отсчёты привода на обеих границах контакта', action.start_s, severity='unknown')
    return errors
