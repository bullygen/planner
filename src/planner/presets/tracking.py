"""Порядок сеансов связи и горизонт расчёта для заданной аппаратуры."""
from copy import deepcopy


def delivery_order(system):
    """Каждый передатчик считывает готовую запись своего приёмника."""
    return [{"name": f"{observation}-before-{transfer['id']}", "kind": "hard",
             "expression":{"kind":"precedence", "before":observation, "after":transfer["id"]}}
            for transfer in system["transfers"] for observation in transfer["observation_ids"]]


def recording_cycles(definition, *, rounds, first_deadline_s, cycle_s=20.):
    """Repeat the science exposure and request one downlink per telescope and cycle."""
    # У обоих бортов одна возможность связи после записи и один срок доставки.
    # Только GDS назначает порядок и моменты контактов с общей станцией.
    first_contact = definition["transfers"][0]
    if len(definition["transfers"]) == 1:
        definition["transfers"].append({**deepcopy(first_contact), "id":"deliver-second",
            "connection_id":"second-link", "instrument_ids":["second-receiver"]})
    for contact in definition["transfers"]:
        contact["deadline_s"] = first_deadline_s
    # Каждый новый контакт доставляет запись именно своего цикла.
    observations = tuple(definition["observations"])
    transfers = tuple(definition["transfers"])
    for number in range(1, rounds):
        shift = cycle_s * number
        suffix = "-" + str(number + 1)
        for row in observations:
            definition["observations"].append({**deepcopy(row), "id": row["id"] + suffix})
        for row in transfers:
            definition["transfers"].append({**deepcopy(row), "id": row["id"] + suffix,
                "observation_ids": [name + suffix for name in row["observation_ids"]],
                "deadline_s": row["deadline_s"] + shift})
    definition["constraints"] = delivery_order(definition)


def set_session_horizon(project, world, horizon_s):
    """Keep antenna, spacecraft simulation and power accounting on the same interval."""
    world['horizon_s'] = horizon_s
    for name in {row['input_ref'] for row in world['model_bindings']}:
        scene = project.get_item(name).snapshot
        config = scene.config
        if 'soap_payload' in config:
            config['resources']['base_power_w'][-1]['end_s'] = horizon_s
            config['soap_payload']['simulation']['interval'] = horizon_s
            for transmitter in config.get('system_transmitters', {}).values():
                drive = transmitter['mount']['axis_drive']
                if drive.get('prepoint_s') == scene.horizon_s:
                    drive['prepoint_s'] = horizon_s
        scene.horizon_s = horizon_s
