from copy import deepcopy
from astropy import units as u
from planner import World


def make_world():
    world = World.draft('screen-reference', inputs=world_inputs(), source=__file__)
    world.settings(
        system_id='Телескоп с двухсекционным экраном',
        epoch_utc='2014-08-23T08:29:43.000Z',
        horizon_s=88.0,
    )
    world.use(
        'telescope.py',
        model_name='telescope-reference',
        panel_position_m=[-1.025, 2.0, 0.0],
        panel_normal=[-1.0, 0.0, 0.0],
        exposure=4.0 * u.s,
    )
    world.place()
    world.place(
        instrument='radiometer',
        on='spacecraft',
    )
    world.place(source='synthetic-point')
    world.place(source='reference-direction')
    world.observe_goals(
        goals=['point-0', 'point-1', 'point-2'],
        instrument_ids=['radiometer'],
    )
    return world


def world_inputs():
    return {
        'calibrations': {
            'tutorial-radiometer': {
                'registry': {
                    'configuration_id': 'tutorial-radiometer',
                    'registry_id': 'tutorial-radiometer',
                    'revision': 1,
                    'schema_version': 'parameter-registry-1.0',
                },
                'defaults': {
                    'confirmation_ref': None,
                    'coverage': ['tutorial-radiometer'],
                    'retrieval_date': '2026-11-22',
                    'source_kind': 'synthetic',
                    'source_url_or_ref': 'declared-radiometer-example',
                },
                'parameters': {
                    'sefd': {'label': 'sefd', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'bandwidth': {'label': 'bandwidth', 'quantity': 'frequency', 'unit': 'Hz'},
                    'polarizations': {'label': 'polarizations', 'quantity': 'count', 'unit': '1'},
                    'efficiency': {'label': 'efficiency', 'quantity': 'dimensionless', 'unit': '1'},
                    'flux': {'label': 'flux', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'reference_flux': {'label': 'reference_flux', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'amplitude': {'label': 'amplitude', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'center': {'label': 'center', 'quantity': 'frequency', 'unit': 'Hz'},
                    'sigma': {'label': 'sigma', 'quantity': 'frequency', 'unit': 'Hz'},
                    'source_slope': {'label': 'source_slope', 'quantity': 'flux_density', 'unit': 'Jy'},
                    'reference_slope': {'label': 'reference_slope', 'quantity': 'flux_density', 'unit': 'Jy'},
                },
            },
        },
        'precedence': {
            'point-2': {
                'point-0': {'kind': 'hard', 'name': 'reference-before-point-0'},
                'point-1': {'kind': 'hard', 'name': 'reference-before-point-1'},
            },
        },
        'model_headers': {
            'telescope-reference': {
                'model': {
                    'provenance': {
                        'instrument_inputs': 'receiver-frame line and linear continua, synthetic thermal noise',
                        'production_configuration': False,
                        'purpose': 'sunshade_geometry',
                        'screen': {
                            'generator': 'screen_geometry',
                            'source_sha256': '8354c6dcb3a59adb8f09fa130b969606a6e050e7abf377691c9c08b9adc96f14',
                        },
                    },
                },
                'scenario': {
                    'name': 'spacecraft-demo',
                    'goal_reference_fields': {
                        'batch_anchor_goal_id': 'one',
                        'calibrates_goal_id': 'one',
                        'calibrates_goal_ids': 'many',
                        'calibration_goal_id': 'one',
                        'dump_goal_id': 'one',
                        'hold_for': 'one',
                        'service_goal_id': 'one',
                        'services_goal_id': 'one',
                        'stabilization_goal_id': 'one',
                        'transition_to': 'one',
                    },
                },
                'profile': {'name': 'spacecraft'},
                'collection': {'name': 'spacecraft-demo-goals'},
                'configuration': {'radiometer': 'single-dish-radiometry-1.0'},
            },
        },
    }


if __name__ == "__main__":
    world = make_world()
