"""PNG schedules retain both the contact and the saved motion of its transmitter."""
from types import SimpleNamespace

from matplotlib.figure import Figure

from planner.domain import Action, EngineProfile, Goals, ScenarioSnapshot, ScheduleCandidate
from planner.runtime.telemetry.schedule_plot import draw_schedule_rows


def test_overlapping_contacts_share_no_pixels_with_each_other_or_the_drive():
    scene = ScenarioSnapshot(name='flight', scenario='spacecraft', epoch_utc='2026-01-01T00:00:00Z',
                             horizon_s=30, time_quantum_s=1, profile=EngineProfile(name='profile'))
    def contact(name, start, duration):
        return Action(name=name, goal_id=name, kind='downlink_a', target_id='station', start_s=start,
                      duration_s=duration, resources=['brtk_a'])
    first, second, adjacent = contact('first', 10, 5), contact('second', 12, 2), contact('adjacent', 15, 2)
    first.provenance['calendar_modes'] = {'brtk_a': 'lock'}
    plan = ScheduleCandidate(name='plan', scenario=scene, goals=Goals(name='goals'), actions=[second, adjacent, first])
    samples = [{'transmitter_axes': [{'action_id': 'first', 'channel_id': 'a', 'station_id': 'station',
                'time_s': t, 'mode': mode}]} for t, mode in [(8, 'track'), (10, 'transmit'), (15, 'transmit')]]
    twin = SimpleNamespace(schedule=plan, executed_actions=[], telemetry=samples)
    figure = Figure()
    axis = figure.subplots()
    draw_schedule_rows(figure, axis, twin)
    assert [tick.get_text() for tick in axis.get_yticklabels()] == [
        'brtk_a, Передача (TX)', 'brtk_a, Передача (TX)', 'brtk_a, Привод']
    rectangles = [(r.get_x(), r.get_width(), round(r.get_y() + r.get_height()/2)) for r in axis.patches]
    assert rectangles == [(10, 5, 0), (15, 2, 0), (12, 2, 1), (8, 7, 2)]
    assert axis.yaxis_inverted()
