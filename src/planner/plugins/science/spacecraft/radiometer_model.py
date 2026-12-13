"""Explicit instrument/passport boundary for the Single Dish Gaussian model."""

from copy import deepcopy

import numpy as np

from planner.errors import PlannerError
from planner.plugins.experiment.world.program import MountedReceiver
from planner.ports.schema import packaged_validator, validate_science_data
from planner.physics.statistics.statistics import covariance_matrix
from planner.physics.units import convert_value
from planner.plugins.parameters import ParameterRegistry
from planner.ports.runtime_budget import memory_budget_bytes


def schema():
    return packaged_validator(__package__, 'single-dish-radiometry-1.0').schema


def configuration(scenario):
    value = deepcopy(scenario.config.get("science", {}).get("radiometer"))
    validate_science_data(value, packaged_validator(__package__, 'single-dish-radiometry-1.0'),
        code='0961_RADIOMETER_CONFIG_INVALID', invalid_json='Нужна конечная JSON конфигурация радиометра',
        invalid_schema='Задайте science.radiometer по схеме модели')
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
    _pair(model, band, names, reference.name)


def _pair(model, band, names, off):
    if not names or len(set(names)) != len(names) or off in names:
        raise ValueError('Укажите разные научные экспозиции и отдельную опорную экспозицию')
    pairs = {(row['band'], row['on_goal']): row for row in model.get('on_off_pairs', [])}
    for name in names:
        pairs[band, name] = {'on_goal': name, 'off_goal': off, 'band': band}
    model['on_off_pairs'] = list(pairs.values())


class MountedRadiometer(MountedReceiver):
    """Set the sensitivity and reference scans of a single-band radiometer."""

    def _radiometer(self):
        config = self.model.scenario.config
        profile = config.get('science', {}).get('radiometer', {})
        entry = config.get('system_instruments', {}).get(self.native, {})
        bands = entry.get('observation_contract', {}).get('instrument', {}).get('bands', [])
        if len(bands) != 1 or bands[0] not in profile.get('receivers', {}):
            raise PlannerError('RECEIVER_CONFIGURATION_INVALID', f'Для прибора «{self.name}» требуется радиометр с одной известной полосой')
        return profile, bands[0]

    @property
    def sefd(self):
        from astropy import units as u
        profile, band = self._radiometer()
        registry = ParameterRegistry.from_dict(profile['parameter_registry'])
        return registry.get(profile['receivers'][band]['sefd']).require_value('Jy') * u.Jy

    @sefd.setter
    def sefd(self, value):
        from astropy import units as u
        from dataclasses import replace
        profile, band = self._radiometer()
        registry = ParameterRegistry.from_dict(profile['parameter_registry'])
        record = registry.get(profile['receivers'][band]['sefd'])
        measured = value if isinstance(value, u.Quantity) else u.Quantity(value, u.Jy)
        if measured <= 0 * u.Jy:
            raise PlannerError('RADIOMETER_INPUT_INVALID', f'Для прибора «{self.name}» нужна положительная SEFD в Ян')
        changed = replace(record, value=float(measured.to_value(record.unit, equivalencies=None)))
        records = tuple(changed if row.parameter_id == record.parameter_id else row for row in registry.parameters)
        profile['parameter_registry'] = replace(registry, parameters=records).to_dict()

    def _configure(self, mode, parameters):
        if mode not in ('spectrum', 'on_off') or parameters.keys() != {'on', 'reference'}:
            raise PlannerError('RECEIVER_CONFIGURATION_INVALID', 'Выберите парный режим, рабочие и опорную экспозиции')
        profile, band = self._radiometer()
        _pair(profile, band, parameters['on'], parameters['reference'])

    def spectrum(self, *, on, reference):
        """Keep earlier single-dish programs readable."""
        self.configure(mode='spectrum', on=on, reference=reference)
