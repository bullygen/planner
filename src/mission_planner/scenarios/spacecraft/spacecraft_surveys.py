"""Spacecraft: воспроизводимые входы учебного обзора 24 точек.

Это явно синтетический пример, а не подбор реальных источников или замена
приборной модели. Формирование настоящих обзоров — spacecraft_mission.py.
"""

import math
from copy import deepcopy

from mission_planner.domain import Goals, ScheduleCandidate
from mission_planner.scenarios.spacecraft.spacecraft import demo_intent
from mission_planner.scenarios.spacecraft.spacecraft_mission import spectral_survey_intent
from mission_planner.scenarios.svlbi import demo_resources


def demo_survey_inputs():
    """24 разных поднаправления учебного поля, заданные явно; 600 s на точку."""
    scenario = demo_intent(scan_count=1).scenario
    scenario.horizon_s, scenario.time_quantum_s = 18000., 10.
    scenario.config['resources'] = demo_resources(scenario.horizon_s)
    scenario.config['soap_payload']['simulation']['output_step'] = 10.
    scenario.config['transition'].update(max_native_evaluations=300,
                                        idle_hold_parameters={'additional_power_w': 20.})
    center = scenario.config['sources'][0]
    sources = [{**deepcopy(center), 'source_id': f'synthetic-survey-{i:02}',
                'ra_rad': (center['ra_rad'] + i * .0002) % (2 * math.pi),
                'mode': 'spectral_survey', 'priority': 1., 'scientific_value': 1., 'urgency': 0.,
                'provenance': {'synthetic': True, 'construction': 'explicit_RA_offsets_rad',
                               'offset_rad': i * .0002, 'not_a_measured_source_catalogue': True}}
               for i in range(24)]
    scenario.config['sources'] = sources
    contract = {'required_exposure_s': 600., 'roll_rad': 0., 'pointing_tolerance_rad': 1e-4,
                'partial_science_allowed': False, 'flag_is_calibration_needed': False,
                'instrument': {'name': 'synthetic-survey-receiver', 'provenance': {'synthetic': True},
                               'exclusive_resources': ['sd-receiver'], 'additional_power_w': 20., 'bands': ['GP2'],
                               'recording_streams': [{'sample_rate_hz': 4e9, 'bits_per_sample': 2, 'streams': 1,
                                                      'representation': 'real', 'group_fractions': [1., 0., 0., 0., 0., 0., 0.]}]}}
    survey = spectral_survey_intent(scenario, sources, name='spectral-survey', start_s=0., end_s=18000.,
        contracts={source['source_id']: deepcopy(contract) for source in sources},
        orientation={'telescope_axis_body': [1., 0., 0.], 'reference_axis_body': [0., 0., 1.]})
    goals = survey.goals.get_items()
    initial = [{goal.name: float(120 + i * 720) for i, goal in enumerate(order)}
               for order in (goals, list(reversed(goals)))]
    mission = ScheduleCandidate(name='survey-mission', scenario=scenario.clone(), goals=Goals(name='mission-goals'))
    return mission, survey, initial

