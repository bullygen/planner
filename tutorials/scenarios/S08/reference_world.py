from copy import deepcopy
from pathlib import Path
from astropy import units as u
from planner import World


def make_world():
    world = World.draft('screen-reference', inputs=Path(__file__).with_name("reference_world_inputs.json"))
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


if __name__ == "__main__":
    world = make_world()
