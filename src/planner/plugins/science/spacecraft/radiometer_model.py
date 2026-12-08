"""Explicit instrument/passport boundary for the Single Dish Gaussian model."""

import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

import numpy as np
from jsonschema import Draft202012Validator
from referencing import Registry

from planner.errors import PlannerError
from planner.physics.statistics.statistics import covariance_matrix
from planner.physics.units import convert_value
from planner.plugins.parameters import ParameterRegistry
from planner.ports.runtime_budget import memory_budget_bytes


@lru_cache(maxsize=1)
def schema():
    return json.loads(Path(__file__).with_name("schemas").joinpath("single-dish-radiometry-1.0.json").read_text())


def configuration(scenario):
    value = deepcopy(scenario.config.get("science", {}).get("radiometer"))
    try:
        json.dumps(value, allow_nan=False)
        error = next(Draft202012Validator(schema(), registry=Registry()).iter_errors(value), None)
    except (TypeError, ValueError, OverflowError) as error:
        raise PlannerError("RADIOMETER_CONFIG_INVALID", "Нужна конечная JSON конфигурация радиометра") from error
    if error is not None:
        raise PlannerError("RADIOMETER_CONFIG_INVALID", "Задайте science.radiometer по схеме модели",
                           path=list(error.absolute_path), reason=error.message)
    keys = [(row["target_id"], row["band"]) for row in value["sources"]]
    if len(keys) != len(set(keys)) or any(row["band"] not in value["receivers"] for row in value["sources"]):
        raise PlannerError("RADIOMETER_CONFIG_INVALID", "Нужны уникальные source/band с объявленными приёмниками")
    if type(value.get("memory_budget_bytes", 1)) is not int:
        raise PlannerError("SCIENCE_MEMORY_CONFIG", "memory_budget_bytes задаётся целым числом")
    return value, ParameterRegistry.from_dict(value["parameter_registry"])


def require_memory(observations, parameters, config, *, extra_bytes=0):
    """Reserve dense workspaces and Python payload before allocating covariance."""
    limit = config.get("memory_budget_bytes", 256 * 1024**2)
    if (job := memory_budget_bytes()) is not None:
        limit = min(limit, job)
    estimate = extra_bytes + 160 * observations**2 + 128 * observations * parameters + 96 * parameters**2
    if estimate > limit:
        raise PlannerError("SCIENCE_MEMORY_BUDGET", "Плотная Gaussian задача превышает объявленный бюджет",
                           estimated_bytes=estimate, memory_budget_bytes=limit)
    return {"estimated_bytes": estimate, "memory_budget_bytes": limit,
            "accounting": "dense-workspace-and-python-payload-reserve; not-measured-peak"}


def additive_covariance(noise, rows, config):
    """Select the declared joint covariance; never diagonalize correlated calibration."""
    if noise["type"] == "independent":
        return np.zeros((len(rows), len(rows)))
    keys = [(row["action_id"], row["band"]) for row in noise["observation_keys"]]
    if len(keys) != len(set(keys)):
        raise PlannerError("RADIOMETER_CONFIG_INVALID", "Повтор observation key в covariance")
    require_memory(len(keys), len(config["sources"]), config)
    scale = convert_value(1., noise["unit"], "Jy2", field="additive_covariance")
    covariance = covariance_matrix(noise["covariance"], size=len(keys)) * scale
    index = {key: i for i, key in enumerate(keys)}
    selected = [(row["observation_id"], row["band"]) for row in rows]
    if any(key not in index for key in selected):
        raise PlannerError("RADIOMETER_CONFIG_INVALID", "Covariance должна явно покрывать все пригодные наблюдения")
    return covariance[np.ix_([index[key] for key in selected], [index[key] for key in selected])]


def receiver_values(registry, definition):
    values = {key: registry.get(definition[key]).require_value(unit) for key, unit in
              (("sefd", "Jy"), ("bandwidth", "Hz"), ("polarizations", "1"), ("efficiency", "1"))}
    if values["polarizations"] not in (1., 2.):
        raise PlannerError("RADIOMETER_CONFIG_INVALID", "npol должен быть равен 1 или 2")
    return dict(sefd_jy=values["sefd"], bandwidth_hz=values["bandwidth"],
                polarizations=int(values["polarizations"]), efficiency=values["efficiency"])


def assign_reference(model, *, band, on, reference):
    """Associate each science exposure with its actual reference, preserving the other pairs."""
    names = [goal.name for goal in on]
    if not names or len(set(names)) != len(names) or reference.name in names:
        raise ValueError('Укажите разные научные экспозиции и отдельную опорную экспозицию')
    pairs = {(row['band'], row['on_goal']): row for row in model.get('on_off_pairs', [])}
    for name in names:
        pairs[band, name] = {'on_goal': name, 'off_goal': reference.name, 'band': band}
    model['on_off_pairs'] = list(pairs.values())
